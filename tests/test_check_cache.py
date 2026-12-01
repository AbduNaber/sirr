"""The kept results of the check before start of a port (D-08).

The same protocols on the same port are not checked again: no sample message is made a
second time. A changed schema or parser is checked again; a refusal is kept and refused
again; a kept file that cannot be read is ignored; at most ``MAX_ENTRIES`` are kept, each
written atomically.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import pytest

from conftest import PROJECT_ROOT, free_udp_port
from sirr.decoding import DecodeResult, TechnicalError
from sirr.protocols.library import DataFolder
from sirr.run import check_cache
from sirr.run.app import StartupError, check_line, create_apps
from sirr.run.check_cache import MAX_ENTRIES, cache_folder, check_key, check_port, keep, prune, read_kept
from sirr.run.shared import CHECK_VERSION, CheckResult

DEMO = PROJECT_ROOT / "schemas" / "demo" / "demo_protocol.ksy"
PARSER = [("demo_protocol.py", b"# the parser")]

requires_compiler = pytest.mark.skipif(shutil.which("kaitai-struct-compiler") is None,
                                       reason="Kaitai Struct compiler is not installed")


class _Decoder:
    """Reads every datagram to its end (``ok``), or none."""

    def __init__(self, ok: bool) -> None:
        self.ok = ok

    def decode(self, payload: bytes) -> DecodeResult:
        if self.ok:
            return DecodeResult(object(), None, len(payload), len(payload))  # type: ignore[arg-type]
        return DecodeResult(None, TechnicalError("EndOfStreamError", "x", 0), len(payload), 0)


@pytest.fixture
def generated(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts the sample generators made (one per sample message of the check)."""
    import sirr.send.ksy_sample as ksy_sample

    made: list[int] = []
    real = ksy_sample.KsySampleGenerator

    class Counted(real):  # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
            made.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(ksy_sample, "KsySampleGenerator", Counted)
    return made


def _check(root: Path, schemas: list[Path], ok: tuple[bool, bool] = (False, False),
           parsers: list[list[tuple[str, bytes]]] | None = None, port: int = 9004) -> tuple[CheckResult, bool]:
    return check_port(root, port, ["meter", "status"], [_Decoder(ok[0]), _Decoder(ok[1])],  # type: ignore[list-item]
                      [False, False], schemas, [None, None], parsers or [PARSER, PARSER])


def test_the_same_inputs_are_not_checked_again(tmp_path: Path, generated: list[int]) -> None:
    first, kept = _check(tmp_path, [DEMO, DEMO])
    assert not kept and generated and first.problem is None
    made = len(generated)
    second, kept = _check(tmp_path, [DEMO, DEMO])
    assert kept and len(generated) == made  # no sample message made again
    assert second == first  # the notes and the sizes come back the same
    files = list(cache_folder(tmp_path).iterdir())
    assert len(files) == 1 and files[0].suffix == ".json"
    assert cache_folder(tmp_path) == tmp_path / ".cache" / "checks"
    # Another port, another order, other names: other inputs, checked again.
    assert not _check(tmp_path, [DEMO, DEMO], port=9005)[1]
    assert len(list(cache_folder(tmp_path).iterdir())) == 2


def test_a_changed_schema_or_parser_is_checked_again(tmp_path: Path, generated: list[int]) -> None:
    schema = tmp_path / "meter.ksy"
    schema.write_bytes(DEMO.read_bytes())
    assert not _check(tmp_path, [schema, DEMO])[1]
    assert _check(tmp_path, [schema, DEMO])[1]
    os.utime(schema, (1, 1))  # a time alone changes nothing: the key is the contents
    assert _check(tmp_path, [schema, DEMO])[1]
    schema.write_bytes(DEMO.read_bytes() + b"\n# changed\n")
    made = len(generated)
    assert not _check(tmp_path, [schema, DEMO])[1] and len(generated) > made
    assert not _check(tmp_path, [schema, DEMO], parsers=[[("demo_protocol.py", b"# other")], PARSER])[1]
    assert _check(tmp_path, [schema, DEMO], parsers=[[("demo_protocol.py", b"# other")], PARSER])[1]


def test_the_key_names_the_check_version_and_every_input(monkeypatch: pytest.MonkeyPatch) -> None:
    key = check_key(9004, ["meter", "status"], [b"a", None], [PARSER, PARSER])
    assert re.fullmatch(r"[0-9a-f]{64}", key)
    assert key == check_key(9004, ["meter", "status"], [b"a", None], [PARSER, PARSER])
    others = {check_key(9005, ["meter", "status"], [b"a", None], [PARSER, PARSER]),
              check_key(9004, ["status", "meter"], [b"a", None], [PARSER, PARSER]),
              check_key(9004, ["meter", "status"], [b"a", b""], [PARSER, PARSER]),
              check_key(9004, ["meter", "status"], [b"ab", None], [PARSER, PARSER]),
              check_key(9004, ["meter", "status"], [b"a", None], [PARSER, [("x.py", b"")]]),
              check_key(9004, ["meter", "status"], [b"a", None], [PARSER, PARSER], samples=5)}
    monkeypatch.setattr(check_cache, "CHECK_VERSION", CHECK_VERSION + 1)
    others.add(check_key(9004, ["meter", "status"], [b"a", None], [PARSER, PARSER]))
    assert key not in others and len(others) == 7


def test_a_refusal_is_kept_and_refused_again_at_once(tmp_path: Path, generated: list[int]) -> None:
    # Both read every sample to its end and neither has an ID check: SIRR cannot tell them apart.
    first, kept = _check(tmp_path, [DEMO, DEMO], ok=(True, True))
    assert not kept and first.problem and first.problem.startswith(
        "meter and status share port 9004, and SIRR cannot tell them apart: ")
    made = len(generated)
    second, kept = _check(tmp_path, [DEMO, DEMO], ok=(True, True))
    assert kept and second == first and len(generated) == made


def test_a_file_that_cannot_be_read_is_ignored(tmp_path: Path, generated: list[int]) -> None:
    result, _ = _check(tmp_path, [DEMO, DEMO])
    (path,) = cache_folder(tmp_path).iterdir()
    good = path.read_text(encoding="utf-8")
    for broken in ("{not json", "", "[]", '{"check": 1}',
                   good.replace('"problem": null', '"problem": 3'),
                   json.dumps({**json.loads(good), "sizes": [None]}),  # one size for two protocols
                   json.dumps({**json.loads(good), "check": CHECK_VERSION + 1}),
                   json.dumps({**json.loads(good), "key": "0" * 64})):
        path.write_text(broken, encoding="utf-8")
        made = len(generated)
        again, kept = _check(tmp_path, [DEMO, DEMO])
        assert not kept and len(generated) > made and again == result  # checked again
        assert json.loads(path.read_text(encoding="utf-8")) == json.loads(good)  # and kept again
    path.write_bytes(b"\xff\xfe")
    assert not _check(tmp_path, [DEMO, DEMO])[1]


def test_a_schema_that_cannot_be_read_is_checked_without_the_kept_results(tmp_path: Path) -> None:
    result, kept = _check(tmp_path, [tmp_path / "gone.ksy", DEMO])
    assert not kept and not cache_folder(tmp_path).exists()
    assert result.notes and result.notes[0].startswith("meter: no sample messages could be made")


def test_at_most_max_entries_are_kept_the_least_recently_used_go(tmp_path: Path) -> None:
    folder = tmp_path / "checks"
    keys = [f"{n:064x}" for n in range(MAX_ENTRIES + 3)]
    for number, key in enumerate(keys):
        assert keep(folder, key, CheckResult(None, (), (None,)))
        os.utime(folder / f"{key}.json", (1000 + number, 1000 + number))
    names = sorted(path.stem for path in folder.glob("*.json"))
    assert names == keys[3:]
    # A read makes an entry the most recent: it stays when others go.
    assert read_kept(folder, keys[3], 1) == CheckResult(None, (), (None,))
    assert keep(folder, "f" * 64, CheckResult(None, (), (None,)))
    assert (folder / f"{keys[3]}.json").exists() and not (folder / f"{keys[4]}.json").exists()
    # A temporary file left by a process that ended while writing goes too, after a while.
    left = folder / f".{keys[5]}.123.tmp"
    left.write_text("{", encoding="utf-8")
    prune(folder)
    assert left.exists()
    os.utime(left, (1, 1))
    prune(folder)
    assert not left.exists() and len(list(folder.glob("*.json"))) == MAX_ENTRIES


def test_a_result_is_written_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "checks"
    key = "a" * 64
    replaced: list[tuple[Path, Path]] = []
    real = os.replace

    def replace(source: str | Path, target: str | Path) -> None:
        source, target = Path(source), Path(target)
        assert not target.exists()  # nothing at the place before the whole file is written
        assert json.loads(source.read_text(encoding="utf-8"))["key"] == key
        replaced.append((source, target))
        real(source, target)

    monkeypatch.setattr(check_cache.os, "replace", replace)
    assert keep(folder, key, CheckResult("no", ("a note",), ()))
    ((source, target),) = replaced
    assert source.parent == folder and source.name.endswith(".tmp") and target == folder / f"{key}.json"
    assert read_kept(folder, key, 2) == CheckResult("no", ("a note",), ())
    assert [path.name for path in folder.iterdir()] == [target.name]  # no temporary file is left

    def failing(source: str | Path, target: str | Path) -> None:
        raise PermissionError("in use")

    monkeypatch.setattr(check_cache.os, "replace", failing)
    assert not keep(folder, "b" * 64, CheckResult(None, (), (1, 2)))  # not kept; nothing else happens
    assert [path.name for path in folder.iterdir()] == [target.name]


def test_the_line_of_the_check() -> None:
    assert check_line(9004, ["meter", "status"], 2.414) == "Check of udp/9004 (meter, status): 2.41 s"
    assert check_line(9004, ["meter", "status"], None) == "Check of udp/9004 (meter, status): kept result"


# With compiled protocols -------------------------------------------------------------------

METER = """#pragma endian big
struct Meter { u8 msg_id; std::assert(msg_id == 0x01, "not METER"); u32 time; s32 flow; s32 pressure; u16 level; };
Meter meter @ 0x00;
"""
STATUS = """#pragma endian big
struct Status { u32 counter; u16 mode; u16 voltage; u32 errors; u32 uptime; };
Status status @ 0x00;
"""
TWIN = STATUS.replace("Status", "Twin").replace("status", "twin")


def _install(data: DataFolder, tmp_path: Path, name: str, text: str) -> None:
    from sirr.protocols.add import add_protocol

    source = tmp_path / f"{name}.hexpat"
    source.write_text(text, encoding="utf-8")
    assert add_protocol(data, source).ok


def _runs(data: DataFolder, names: list[str], port: int) -> list:  # type: ignore[type-arg]
    from sirr.run.runspec import build_runs

    data.settings_file.write_text("[network]\nbind_ip = 127.0.0.1\n", encoding="utf-8")
    return build_runs(data, names, [port], None, "sirr run")


@requires_compiler
def test_create_apps_keeps_the_check_and_reports_its_time(data_folder: Path, tmp_path: Path,
                                                          generated: list[int]) -> None:
    data = DataFolder(data_folder)
    data.ensure()
    for name, text in (("meter", METER), ("status", STATUS), ("twin", TWIN)):
        _install(data, tmp_path, name, text)
    port = free_udp_port()
    lines: list[str] = []
    apps, notes = create_apps(_runs(data, ["meter", "status"], port), lines.append)
    sizes = [app.receiver._member.size for app in apps[:2]]  # type: ignore[union-attr]
    assert re.fullmatch(rf"Check of udp/{port} \(meter, status\): \d+\.\d\d s", lines[0]) and len(lines) == 1
    made = len(generated)
    assert made
    again, notes_again = create_apps(_runs(data, ["meter", "status"], port), lines.append)
    assert lines[1] == f"Check of udp/{port} (meter, status): kept result" and len(generated) == made
    assert notes_again == notes and [app.receiver._member.size for app in again[:2]] == sizes == [15, 16]  # type: ignore[union-attr]
    # A refusal is kept: the same message at once, after its line.
    with pytest.raises(StartupError) as first:
        create_apps(_runs(data, ["status", "twin"], port), lines.append)
    made = len(generated)
    with pytest.raises(StartupError) as second:
        create_apps(_runs(data, ["status", "twin"], port), lines.append)
    assert str(second.value) == str(first.value) and "cannot tell them apart" in str(first.value)
    assert lines[3] == f"Check of udp/{port} (status, twin): kept result" and len(generated) == made
    # One protocol alone on its port is not checked: no line.
    create_apps(_runs(data, ["meter"], port), lines.append)
    assert len(lines) == 4
    # protocol update: a new schema and parser, checked again.
    from sirr.protocols.add import add_protocol

    source = tmp_path / "meter.hexpat"
    source.write_text(METER.replace("u16 level;", "u16 level; u8 extra;"), encoding="utf-8")
    assert add_protocol(data, source, update=True).ok
    create_apps(_runs(data, ["meter", "status"], port), lines.append)
    assert lines[4].startswith(f"Check of udp/{port} (meter, status): ") and not lines[4].endswith("kept result")
