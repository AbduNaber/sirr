"""Outlines of a protocol's files for an editor: sirr.protocols.outline and
``/api/outline`` of ``sirr report``. Only the demo protocol and the synthetic fixtures are used."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from conftest import PROJECT_ROOT
from sirr.protocols.library import DataFolder
from sirr.protocols.outline import OutlineError, hexpat_outline, ksy_outline, outline_file, rules_outline
from sirr.report.server import ReportServer

IMHEX = PROJECT_ROOT / "tests" / "fixtures" / "imhex"


def _tree(symbols: list[dict[str, Any]]) -> list[Any]:
    return [(s["name"], s["detail"], s["kind"], s["line"], _tree(s["children"])) if s["children"]
            else (s["name"], s["detail"], s["kind"], s["line"]) for s in symbols]


class TestHexpat:
    def test_structs_bitfields_fields_and_the_root(self) -> None:
        symbols, problems = hexpat_outline((IMHEX / "telemetry_message.hexpat").read_text(encoding="utf-8"))
        assert problems == []
        assert [(s["name"], s["kind"], s["line"], s["end"]) for s in symbols] == [
            ("StatusFlags", "bitfield", 5, 9), ("SensorFlags", "bitfield", 11, 15), ("Sensor", "struct", 17, 22),
            ("Header", "struct", 24, 29), ("TelemetryMessage", "struct", 31, 34),
            ("TelemetryMessage", "root", 36, 36)]
        assert _tree(symbols[0]["children"]) == [("active", "1 bit", "field", 6), ("priority", "3 bits", "field", 7),
                                                 ("mode", "4 bits", "field", 8)]
        assert _tree(symbols[4]["children"]) == [("header", "Header", "field", 32),
                                                 ("sensors", "Sensor[header.sensor_count]", "field", 33)]

    def test_enums_ids_and_conditions(self) -> None:
        text = ("#pragma endian little\nenum Mode : u8 {\n  IDLE,\n  ACTIVE = 5\n};\n"
                "struct Message {\n  u8 msg_id;\n  std::assert(msg_id == 0x21, \"not this message\");\n"
                "  Mode mode;\n  if (mode == Mode::ACTIVE) be u16 level;\n  padding[2];\n};\nMessage m @ 0;\n")
        symbols, problems = hexpat_outline(text)
        assert problems == []
        assert _tree(symbols) == [
            ("Mode", "u8", "enum", 2, [("IDLE", "0", "enum-member", 3), ("ACTIVE", "5", "enum-member", 4)]),
            ("Message", "struct", "struct", 6, [("msg_id", "u8 · ID 0x21", "field", 7), ("mode", "Mode", "field", 9),
                                                ("level", "be u16 · if mode == Mode::ACTIVE", "field", 10),
                                                ("padding", "padding[2]", "padding", 11)]),
            ("Message", "the message (placed at 0)", "root", 13)]

    def test_what_is_not_converted_is_marked_and_listed(self) -> None:
        symbols, problems = hexpat_outline((IMHEX / "unsupported_constructs.hexpat").read_text(encoding="utf-8"))
        header = next(s for s in symbols if s["name"] == "Header")
        assert [(c["name"], c["state"]) for c in header["children"]][:3] == [
            ("magic", None), ("length", None), ("u32 * pointer : u32 ;", "unsupported")]
        assert header["children"][-1]["name"] == "tail"
        top = [(s["name"], s["line"]) for s in symbols if s["state"] == "unsupported"]
        assert ("#include", 3) in top and ("fn", 6) in top and ("union", 8) in top
        assert {p["line"] for p in problems} >= {3, 4, 6, 8, 13, 14, 18, 19}
        assert all(p["message"] for p in problems)

    def test_a_pattern_that_cannot_be_read_to_the_end_keeps_what_was_read(self) -> None:
        # A syntax error (struct B is not closed): A is still outlined, the error is a problem.
        symbols, problems = hexpat_outline("struct A { u8 a; };\nstruct B { u8 b;\n")
        assert _tree(symbols) == [("A", "struct", "struct", 1, [("a", "u8", "field", 1)])]
        assert problems == [{"line": 3, "column": 1, "construct": "syntax",
                             "message": "cannot read further: missing '}'"}]
        # A character the lexer does not know: the lines before it are outlined.
        symbols, problems = hexpat_outline("struct A { u8 a; };\nstruct B { u8 ` b; };\n")
        assert [s["name"] for s in symbols] == ["A"] and problems[0]["line"] == 2


class TestKsy:
    def test_the_demo_schema(self) -> None:
        text = (PROJECT_ROOT / "src" / "sirr" / "demo" / "demo_protocol.ksy").read_text(encoding="utf-8")
        symbols, problems = ksy_outline(text)
        assert problems == []
        names = [(s["name"], s["kind"]) for s in symbols]
        assert names[:3] == [("meta", "meta"), ("seq", "seq"), ("instances", "instances")]
        assert ("header", "type") in names and ("operating_mode", "enum") in names
        seq = symbols[1]
        lines = text.splitlines()
        for child in seq["children"]:
            assert lines[child["line"] - 1].strip() == f"- id: {child['name']}"
            assert child["end"] >= child["line"]
        header = next(s for s in symbols if s["name"] == "header")
        assert [c["name"] for c in header["children"][0]["children"]][:2] == ["magic", "version"]
        enum = next(s for s in symbols if s["name"] == "operating_mode")
        assert [(c["name"], c["detail"]) for c in enum["children"]] == [
            ("idle", "0"), ("standby", "1"), ("running", "2"), ("fault", "3")]

    def test_yaml_errors_are_problems(self) -> None:
        symbols, problems = ksy_outline("seq:\n  - id: a\n   type: [\n")
        assert symbols == [] and problems[0]["construct"] == "yaml"


class TestRules:
    def test_fields_rules_and_gaps(self, data_folder: Path) -> None:
        data = DataFolder(data_folder)
        data.ensure()
        path = data.rules_path("demo")
        path.write_text("; a comment\n[status.active #run]\nwhen = status.mode == running\nexpected = true\n\n"
                        "[header.version]\nexpected = 1,\n  2\n", encoding="utf-8")
        answer = outline_file(data, path)
        assert answer["kind"] == "rules" and answer["problems"] == []
        active, version = answer["symbols"]
        assert (active["name"], active["detail"], active["line"], active["end"], active["state"]) == \
            ("status.active", "1 rule", 2, 4, "gap")
        assert [(c["name"], c["kind"]) for c in active["children"]] == [
            ("#run", "rule"), ("gap: status.mode == idle", "gap"), ("gap: status.mode == standby", "gap"),
            ("gap: status.mode == fault", "gap")]
        assert active["children"][0]["detail"] == "when status.mode == running · expected true"
        assert (version["name"], version["detail"], version["children"]) == ("header.version", "expected 1, 2", [])
        # Unsaved text is outlined instead of the file; no copy is left in the data folder.
        unsaved = outline_file(data, path, "[num_samples]\nmax = 8\n")
        assert _tree(unsaved["symbols"]) == [("num_samples", "max 8", "rules-field", 1)]
        assert list(data.temp.iterdir()) == []

    def test_without_a_protocol_there_are_no_gaps(self) -> None:
        (symbol,) = rules_outline("[a #x]\nwhen = b == 1\nmin = 0\n")
        assert symbol["children"][0]["name"] == "#x" and symbol["state"] is None

    def test_files_outside_the_protocols_folder_are_refused(self, data_folder: Path, tmp_path: Path) -> None:
        data = DataFolder(data_folder)
        data.ensure()
        outside = tmp_path / "x.ksy"
        outside.write_text("meta:\n  id: x\n", encoding="utf-8")
        with pytest.raises(OutlineError, match="not in the protocols folder"):
            outline_file(data, outside)
        with pytest.raises(OutlineError, match="an outline is made for"):
            outline_file(data, data.protocol_folder("demo") / "demo.ini")
        # With the text given, nothing is read from the path: any .hexpat can be outlined.
        assert outline_file(data, tmp_path / "draft.hexpat", "struct A { u8 a; };")["symbols"][0]["name"] == "A"


class TestApi:
    @pytest.fixture
    def server(self, data_folder: Path) -> Any:
        data = DataFolder(data_folder)
        data.ensure()
        report = ReportServer(data.recordings)
        report.start()
        yield report
        report.stop()

    def _call(self, report: ReportServer, body: dict[str, Any] | None = None, **query: str) -> Any:
        url = f"http://127.0.0.1:{report.port}/api/outline?token={report.token}"
        url += "".join(f"&{key}={urllib.request.quote(value)}" for key, value in query.items())
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET",
                                         headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    def test_get_and_post(self, server: ReportServer, data_folder: Path) -> None:
        data = DataFolder(data_folder)
        schema = data.protocol_folder("demo_with_rule") / "demo_with_rule.ksy"
        answer = self._call(server, path=str(schema))
        assert answer["kind"] == "ksy" and answer["file"] == str(schema) and answer["symbols"][0]["name"] == "meta"
        rules = self._call(server, path=str(data.rules_path("demo_with_rule")))
        assert [s["name"] for s in rules["symbols"]][:2] == ["header.version", "header.sequence"]
        posted = self._call(server, {"path": str(data.protocol_folder("demo") / "demo.hexpat"),
                                     "text": "struct A { u8 a; };"})
        assert posted["kind"] == "hexpat" and posted["symbols"][0]["name"] == "A"

    def test_errors(self, server: ReportServer, tmp_path: Path) -> None:
        for query in ({"path": str(tmp_path / "x.ksy")}, {}):
            with pytest.raises(urllib.error.HTTPError) as error:
                self._call(server, **query)
            assert error.value.code == 400
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(f"http://127.0.0.1:{server.port}/api/outline?token=wrong&path=x.ksy", timeout=30)
        assert error.value.code == 403
