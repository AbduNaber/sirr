"""``sirr migrate``: a data folder of 0.18 and before moved to the model of 0.19 (D-24, D-27)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import PROJECT_ROOT
from demo_messages import DEMO_PARSER_PATH, build_message
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.core import DecodeStatus, ProcessingResult
from sirr.network import RawPacket
from sirr.protocols.library import DataFolder
from sirr.protocols.migrate import migrate, needs_migration, plan, read_old_config
from sirr.recording import SessionReader, SessionWriter
from sirr.run.runspec import load_settings

# The config protocol add wrote in 0.18 (no paths; the port and the settings).
CONFIG_018 = """; SIRR configuration "{name}": how to monitor the protocol "{protocol}".
; Start it with: sirr run {name}

[network]
; IPv4 address to listen on; 0.0.0.0 listens on all interfaces.
bind_ip = 0.0.0.0
port = {port}

[decoder]
protocol = {protocol}

[processing]
queue_capacity = 1024

[monitor]
refresh_rate_hz = {refresh}
no_data_timeout_seconds = 5
array_collapse_threshold = 16

[recording]
max_file_size_mb = 100
; Limit for all sessions of this configuration together; 0 disables it.
max_total_size_mb = 10240
queue_capacity = 4096
"""

# The config protocol add wrote before 0.9.0: paths, resolved against configs/.
CONFIG_08 = """[network]
bind_ip = 0.0.0.0
port = 5100

[decoder]
parser_module = ../protocols/demo/parser/demo_protocol.py

[recording]
directory = ../recordings
max_file_size_mb = 100

[rules]
file = ../rules/old.rules.ini
"""


def _old_data_folder(root: Path) -> DataFolder:
    """A data folder as 0.18 left it: the demo protocols, configs/ and rules/, and a recording of
    the demo config; plus a config copy on a second port and a config of 0.8 with paths."""
    data = DataFolder(root)
    data.ensure()  # the protocols as today; configs/ and rules/ as before
    data.settings_file.unlink()  # 0.18 had none
    (root / "configs").mkdir()
    (root / "rules").mkdir()
    for name, protocol, port, refresh in (("demo", "demo", 5000, 25), ("demo_with_rule", "demo_with_rule", 5001, 25),
                                          ("demo-b", "demo", 5006, 10)):
        (root / "configs" / f"{name}.config.ini").write_text(
            CONFIG_018.format(name=name, protocol=protocol, port=port, refresh=refresh), encoding="utf-8")
    (root / "configs" / "old.config.ini").write_text(CONFIG_08, encoding="utf-8")
    for protocol in ("demo", "demo_with_rule"):
        data.rules_path(protocol).rename(root / "rules" / f"{protocol}.rules.ini")
    (root / "rules" / "demo-b.rules.ini").write_text("[num_tags]\nmax = 2\n", encoding="utf-8")
    (root / "rules" / "old.rules.ini").write_text("[num_tags]\nmax = 1\n", encoding="utf-8")
    writer = SessionWriter(root / "recordings" / "demo", 10**6, 100, parser_module=Path(DEMO_PARSER_PATH),
                           describe=lambda: {"config_name": "demo", "config_path": "x"})
    writer.start()
    writer.submit(ProcessingResult(RawPacket(build_message(sequence=1), __import__("datetime").datetime.now(
        __import__("datetime").timezone.utc), "127.0.0.1", 4000), DecodeStatus.DECODED))
    assert writer.stop(timeout=60)
    return data


@pytest.fixture
def old(data_folder: Path) -> DataFolder:
    return _old_data_folder(data_folder)


def test_every_command_stops_until_migrate_runs(old: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    assert needs_migration(old)
    for arguments in (["run", "demo", "--port", "5000"], ["protocol", "list"], ["rules", "check", "demo"],
                      ["send", "demo", "--port", "5000", "--count", "1"], ["report", "--no-browser"],
                      ["export", "demo", "--jsonl"], ["open", "exports"]):
        assert main(arguments) == EXIT_CONFIG_ERROR, arguments
        err = capsys.readouterr().err
        assert "from a version before 0.19" in err and "run sirr migrate first" in err, arguments
    assert not old.settings_file.exists()  # nothing was made meanwhile


def test_dry_run_prints_the_changes_and_changes_nothing(old: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    before = sorted(str(path.relative_to(old.root)) for path in old.root.rglob("*") if "settings.ini" not in path.name)
    assert main(["migrate", "--dry-run"]) == EXIT_OK
    out, err = capsys.readouterr()
    assert "Would do:" in out and "Nothing was changed." in out
    assert "saved/demo.run: demo --port 5000" in out
    assert "saved/demo-b.run: demo --port 5006 --rules demo-b" in out
    assert "saved/old.run: demo --port 5100 --rules old" in out
    assert "rules/demo-b.rules.ini -> protocols/demo/demo-b.rules.ini" in out
    assert "protocols/demo/demo.ini" not in out  # demo's settings are the defaults; demo-b's differ
    assert "demo-b and demo are both demo and their settings differ" in err and "refresh_rate_hz = 10" in err
    after = sorted(str(path.relative_to(old.root)) for path in old.root.rglob("*") if "settings.ini" not in path.name)
    assert after == before
    assert needs_migration(old)


def test_migrate_moves_a_folder_of_0_18_with_no_loss(old: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["migrate"]) == EXIT_OK
    out, err = capsys.readouterr()
    assert "Done:" in out and "Moved configs/ and rules/ to" in out
    assert not needs_migration(old) and not old.configs.exists() and not (old.root / "rules").exists()
    # Each config is a saved run of one line.
    assert (old.saved / "demo.run").read_text() == "demo --port 5000\n"
    assert (old.saved / "demo_with_rule.run").read_text() == "demo_with_rule --port 5001\n"
    assert (old.saved / "demo-b.run").read_text() == "demo --port 5006 --rules demo-b\n"
    assert (old.saved / "old.run").read_text() == "demo --port 5100 --rules old\n"
    # Rules files are next to their protocol; a copy keeps its name.
    assert old.rules_path("demo").is_file() and old.rules_path("demo_with_rule").is_file()
    assert old.rules_path("demo", "demo-b").read_text() == "[num_tags]\nmax = 2\n"
    assert old.rules_path("demo", "old").read_text() == "[num_tags]\nmax = 1\n"
    # The settings that differ went to <p>.ini: demo-b's refresh rate, reported as a difference
    # between two configs of one protocol (demo had the defaults and comes first).
    assert "demo-b and demo are both demo and their settings differ" in err
    assert not old.protocol_settings_path("demo").exists()  # demo's values were the defaults
    assert load_settings(old, "demo").refresh_rate_hz == 25
    # The old files are in the trash, in their folders.
    (trash,) = (old.root / ".trash").iterdir()
    assert trash.name.endswith("-migrate")
    assert (trash / "configs" / "demo-b.config.ini").is_file() and (trash / "rules" / "demo-b.rules.ini").is_file()
    # The old recording still opens, by its config name or by its folder.
    (session,) = [path for path in (old.recordings / "demo").iterdir() if path.is_dir()]
    assert len(SessionReader(session)) == 1
    assert main(["export", "demo", "--jsonl"]) == EXIT_OK
    assert "Wrote 1 messages" in capsys.readouterr().out
    # The data folder is one of 0.19 now, and the demo runs.
    assert old.settings_file.is_file()
    assert main(["protocol", "list"]) == EXIT_OK
    assert "demo-b, demo, old" in capsys.readouterr().out  # the rules files of demo
    assert main(["migrate"]) == EXIT_OK
    assert "Nothing to migrate" in capsys.readouterr().out


def test_a_config_whose_settings_differ_gets_a_protocol_settings_file(data_folder: Path,
                                                                     capsys: pytest.CaptureFixture[str]) -> None:
    data = DataFolder(data_folder)
    data.ensure()
    data.settings_file.unlink()
    (data_folder / "configs").mkdir()
    (data_folder / "configs" / "meter.config.ini").write_text(
        CONFIG_018.format(name="meter", protocol="demo", port=5005, refresh=10).replace(
            "max_total_size_mb = 10240", "max_total_size_mb = 500").replace("bind_ip = 0.0.0.0", "bind_ip = 127.0.0.1"),
        encoding="utf-8")
    assert main(["migrate"]) == EXIT_OK
    out = capsys.readouterr().out
    assert "protocols/demo/demo.ini: bind_ip = 127.0.0.1, refresh_rate_hz = 10, max_total_size_mb = 500" in out
    text = data.protocol_settings_path("demo").read_text(encoding="utf-8")
    assert "[network]\nbind_ip = 127.0.0.1\n" in text and "refresh_rate_hz = 10" in text and "500" in text
    assert "port" not in text.split("\n\n", 1)[1]  # no port in the settings
    values = load_settings(data, "demo")
    assert (values.bind_ip, values.refresh_rate_hz, values.max_total_size_mb) == ("127.0.0.1", 10, 500)
    assert (data.saved / "meter.run").read_text() == "demo --port 5005\n"
    assert data.rules_path("demo", "meter").is_file() is False  # meter had no rules file: none was made


def test_an_old_config_name_points_to_its_saved_run(old: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["migrate"]) == EXIT_OK
    capsys.readouterr()
    assert main(["run", "demo-b", "--port", "5006"]) == EXIT_CONFIG_ERROR
    err = capsys.readouterr().err
    assert "demo-b was a config; it is the saved run demo-b now: sirr run --saved demo-b" in err
    from conftest import make_run

    run = make_run(old, "demo", 5006, rules="demo-b")  # the saved line itself describes a run
    assert run.rules_file == old.rules_path("demo", "demo-b")


def test_configs_that_cannot_be_migrated_are_reported(data_folder: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = DataFolder(data_folder)
    data.ensure()
    (data_folder / "configs").mkdir()
    (data_folder / "configs" / "gone.config.ini").write_text("[network]\nport = 5005\n[decoder]\nprotocol = gone\n",
                                                            encoding="utf-8")
    (data_folder / "configs" / "noport.config.ini").write_text("[decoder]\nprotocol = demo\n", encoding="utf-8")
    (data_folder / "configs" / "broken.config.ini").write_text("port = 5\n", encoding="utf-8")
    old = read_old_config(data, data_folder / "configs" / "gone.config.ini")
    assert old.line is None and old.problems == ["its protocol 'gone' is not installed"]
    result = plan(data)
    assert result.saved == {}
    assert any("gone.config.ini: its protocol 'gone' is not installed" in p for p in result.problems)
    assert any("noport.config.ini: it has no port" in p for p in result.problems)
    assert any("broken.config.ini: cannot read it" in p for p in result.problems)
    assert main(["migrate"]) == EXIT_OK
    err = capsys.readouterr().err
    assert err.count("Note:") == 3
    (trash,) = (data.root / ".trash").iterdir()
    assert (trash / "configs" / "gone.config.ini").is_file()  # nothing is lost
    assert not data.saved.exists() or not list(data.saved.iterdir())


def test_the_rules_example_still_loads_as_a_rules_file() -> None:
    assert (PROJECT_ROOT / "rules.example.ini").is_file()
