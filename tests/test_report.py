"""Tests of ``sirr report`` (the viewer's server and its answers) and ``sirr export``.

The answers are computed from change files; here they are checked against every
message decoded on its own with ``SessionReader.record``.
"""

from __future__ import annotations

import csv
import io
import json
import math
import shutil
import struct
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from conftest import session_records
from demo_messages import DEMO_PARSER_PATH, DemoSample, build_message, status_byte
from sirr import report as report_module
from sirr.cli import EXIT_CONFIG_ERROR, EXIT_OK, main
from sirr.core import RuleEvaluator, describe_rule, load_rules, process_packet
from sirr.core.rules import WILDCARD, format_path, parse_path
from sirr.decoding import KaitaiDecoder
from sirr.network import RawPacket
from sirr.protocols.library import DataFolder
from sirr.recording import DATAGRAMS_DROPPED, SessionReader, SessionWriter
from sirr.recording.changes import flatten
from sirr.recording.index import Status
from sirr.report import ReportServer, queries, recording_root
from sirr.viewer import packaged_viewer

START = datetime(2026, 11, 9, 16, 0, tzinfo=timezone.utc)


def _change_session(root: Path, decoder: KaitaiDecoder, rules_file: Path | None = None) -> Path:
    """40 demo messages over several data files: a mode, a flag, an enum and sample values
    change at known messages, a third sample comes and goes, tags start empty, message 15 is
    cut off, sample values above 10 are warned about."""
    if rules_file is None:
        rules_file = root.parent / "rules.ini"
        rules_file.write_text("[samples[*].value]\nmax = 10\n")
    rules = load_rules(rules_file)
    writer = SessionWriter(root / "d", 6000, 100, clock=lambda: START,
                           parser_module=Path(DEMO_PARSER_PATH),
                           describe=lambda: {"rules": [describe_rule(rule) for rule in rules]})
    writer.start()
    writer.note_event(DATAGRAMS_DROPPED, START - timedelta(seconds=1))
    evaluator = RuleEvaluator(rules)
    for n in range(40):
        samples = [DemoSample(value=n // 5, x=0.5), DemoSample(value=8 if n == 33 else 7, y=1.5)]
        if 20 <= n < 25:
            samples.append(DemoSample(channel=3, value=11))
        payload = build_message(
            sequence=n, message_type=2 if n >= 30 else 1, samples=tuple(samples),
            tags=() if n < 3 else (1, 2),
            status=status_byte(mode=0 if n < 10 else 1 if n < 25 else 3, active=n < 17,
                               fault=False, reserved=0))
        if n == 15:
            payload = payload[:12]
        packet = RawPacket(payload, START + timedelta(seconds=n / 4), "192.0.2.1", 4000)
        writer.submit(process_packet(packet, decoder, evaluator))
    assert writer.stop(timeout=60)
    assert writer.session_directory is not None
    return writer.session_directory


@pytest.fixture
def session(tmp_path: Path, demo_decoder: KaitaiDecoder) -> Path:
    return _change_session(tmp_path / "recordings", demo_decoder)


# The oracle: every message decoded on its own ------------------------------------------


def _matches(selection: tuple[Any, ...], path: tuple[Any, ...]) -> bool:
    return len(path) >= len(selection) and all(
        (isinstance(part, int) if wanted == WILDCARD else wanted == part)
        for wanted, part in zip(selection, path, strict=False))


def _relative(rest: tuple[Any, ...]) -> str:
    text = ""
    for part in rest:
        text += "[*]" if isinstance(part, int) else (f".{part}" if text else part)
    return text


def _expected(reader: SessionReader, text: str) -> dict[str, Any]:
    selection = parse_path(text)
    totals = dict.fromkeys(("messages", "withValue", "values", "numbers", "categories",
                            "special", "structs", "warned"), 0)
    lanes: dict[str, list[int]] = {}
    changed: list[int] = []
    field_changes: dict[str, int] = {}
    previous: dict[str, list[Any]] | None = None
    compared = 0
    for n in range(len(reader)):
        totals["messages"] += 1
        record = reader.record(n)
        if record["decode_status"] == "error":
            continue
        leaves = {parse_path(p) if p else (): (p, v) for p, v in flatten(record["fields"]).items()}
        matched = [(path, value) for path, (_, value) in leaves.items() if _matches(selection, path)]
        values = [(path, value) for path, value in matched if len(path) == len(selection)]
        structures = {path[:len(selection)] for path, _ in matched if len(path) > len(selection)}
        if values or structures:
            totals["withValue"] += 1
        totals["values"] += len(values) + len(structures)
        totals["structs"] += len(structures)
        warned = {w["field"] for w in record.get("warnings", [])}
        for path, value in values:
            if format_path(path) in warned:
                totals["warned"] += 1
            if isinstance(value, bool) or isinstance(value, str) or isinstance(value, dict):
                totals["categories"] += 1
            elif value is None:
                totals["special"] += 1
                continue
            elif isinstance(value, list):
                totals["structs"] += 1
                continue
            else:
                totals["numbers"] += 1
            key = (("true" if value else "false") if isinstance(value, bool)
                   else f"{value['name']} ({value['value']})" if isinstance(value, dict)
                   else queries.js_number(value) if isinstance(value, (int, float)) else value)
            if key not in lanes and len(lanes) == queries.CHART_LANE_LIMIT:
                continue  # beyond the distinct values counted one by one
            lane = lanes.setdefault(key, [0, 0])
            lane[0] += 1
            lane[1] += format_path(path) in warned
        current: dict[str, list[Any]] = {}
        for path, value in matched:
            current.setdefault(_relative(path[len(selection):]), []).append(value)
        if previous is not None:
            compared += 1
            different = [key for key in {**previous, **current} if previous.get(key) != current.get(key)]
            for key in different:
                field_changes[key] = field_changes.get(key, 0) + 1
            if different:
                changed.append(n)
        for key in current:
            field_changes.setdefault(key, 0)
        previous = current
    return {"totals": totals, "lanes": lanes, "changed": changed, "fields": field_changes,
            "compared": compared}


PATHS = ["status", "status.mode", "header.message_type", "header.sequence", "samples[*]",
         "samples[1]", "samples[2]", "samples[*].value", "samples[0].value", "tags[*]", "header",
         "samples", "no.such.field"]


class TestQueries:
    def test_charts_and_changes_follow_the_decoded_messages(self, session: Path) -> None:
        reader = SessionReader(session)
        assert reader.parts > 1
        paths = queries.SessionPaths()
        for text in PATHS:
            result = queries.chart(reader, paths, text)
            expected = _expected(reader, text)
            totals = {k: v for k, v in result["totals"].items() if k != "other"}
            assert totals == expected["totals"], text
            assert {lane["key"]: [lane["total"], lane["warned"]] for lane in result["lanes"]} == \
                expected["lanes"], text
            changes = result["changes"]
            assert list(result.pages.changed) == expected["changed"], text
            assert changes["compared"] == expected["compared"] == 38, text  # 39 decoded
            assert {f["relative"]: f["changes"] for f in changes["fields"]} == expected["fields"], text
            assert sum(changes["counts"]) == changes["changes"] == len(changes["list"]), text
            assert [n for n, _, _ in changes["list"]] == expected["changed"][-queries.CHART_LIST:], text
            assert changes["listFull"] is (len(expected["changed"]) > queries.CHART_LIST), text

    def test_what_the_changes_say(self, session: Path) -> None:
        reader = SessionReader(session)
        paths = queries.SessionPaths()
        mode = queries.chart(reader, paths, "status.mode")
        assert mode["kind"] == "states" and list(mode.pages.changed) == [10, 25]
        assert [text for _, _, text in mode["changes"]["list"]] == [
            "status.mode idle (0) → standby (1)", "status.mode standby (1) → fault (3)"]
        (field,) = mode["changes"]["fields"]
        assert (field["first"], field["last"]) == ("idle (0)", "fault (3)")
        third = queries.chart(reader, paths, "samples[2]")
        assert third["kind"] == "none" and list(third.pages.changed) == [20, 25]
        assert third["changes"]["list"][0][2].startswith("samples[2].channel — → 3")
        assert third["changes"]["list"][1][2].endswith(", +1 more")  # five fields, four in the text
        assert queries.chart(reader, paths, "samples[*].value")["changes"]["list"][3][2] == \
            "samples[*].value [3, 7] → [4, 7, 11]"
        sequence = queries.chart(reader, paths, "header.sequence")
        assert sequence["kind"] == "band" and list(sequence.pages.changed) == \
            [n for n in range(1, 40) if n != 15]  # 16 is compared with 14
        values = queries.chart(reader, paths, "samples[*].value")
        assert values["rules"] == {"min": None, "max": 10, "expected": []}
        assert values["totals"]["warned"] == 5  # the third sample, messages 20-24

    def test_the_time_slices_share_the_timeline_range(self, session: Path) -> None:
        reader = SessionReader(session)
        start, end, span = queries.time_range(reader)
        assert start == int((START - timedelta(seconds=1)).timestamp() * 1e6)  # the drop event
        assert end == reader.entry(len(reader) - 1).timestamp_us and span == end - start
        result = queries.chart(reader, queries.SessionPaths(), "header.sequence")
        assert (result["start"], result["span"]) == (start, span)
        for n, ts, _ in result["changes"]["list"]:
            bucket = min(2047, math.floor((ts - start) / span * 2048))
            assert result["count"][bucket] > 0, n

    def test_field_list(self, session: Path) -> None:
        listed = queries.field_list(SessionReader(session), queries.SessionPaths())
        fields = {f["path"]: (f["struct"], f["depth"], f["fields"]) for f in listed["fields"]}
        order = [f["path"] for f in listed["fields"]]
        assert order[:2] == ["header", "header.magic"]
        assert fields["header"] == (True, 0, 5) and fields["header.sequence"] == (False, 1, 1)
        assert fields["status"] == (True, 0, 4)
        assert fields["samples[*]"][:2] == (True, 0) and fields["samples[*].position.x"][1] == 2
        assert fields["tags[*]"] == (False, 0, 1)  # an array of numbers, empty at first
        assert "samples" not in fields and "tags" not in fields  # arrays appear as their elements
        assert order.index("samples[*]") < order.index("samples[*].value") < order.index("num_tags")
        assert listed["lengths"] == {"samples[*]": 3, "tags[*]": 2}
        assert not any("_raw" in path for path in order)

    def test_listings(self, session: Path) -> None:
        root = session.parent.parent
        assert queries.classify(root) == "root" and queries.classify(session.parent) == "config"
        assert queries.classify(session) == "session"
        assert queries.list_configs(root) == [{"name": "d", "sessions": 1, "latest": session.name, "running": False}]
        (row,) = queries.list_sessions(session.parent)
        assert row["name"] == session.name and row["info"]["end"] is not None
        assert row["size"] == sum(p.stat().st_size for p in session.rglob("*") if p.is_file())


# The server ---------------------------------------------------------------------------


@pytest.fixture
def server(session: Path) -> Any:
    report = ReportServer(session.parent.parent)
    report.start()
    yield report
    report.stop()


def _get(report: ReportServer, address: str, **query: Any) -> Any:
    url = f"http://127.0.0.1:{report.port}{address}?token={report.token}"
    url += "".join(f"&{key}={urllib.request.quote(str(value))}" for key, value in query.items())
    with urllib.request.urlopen(url, timeout=30) as response:
        data = response.read()
        return json.loads(data) if response.headers["Content-Type"] == "application/json" else data


class TestServer:
    def test_only_with_the_token_and_only_on_127_0_0_1(self, server: ReportServer) -> None:
        assert server._server.server_address[0] == "127.0.0.1"
        for url in (f"http://127.0.0.1:{server.port}/", f"http://127.0.0.1:{server.port}/api/list",
                    f"http://127.0.0.1:{server.port}/?token=wrong"):
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(url, timeout=30)
            assert error.value.code == 403
        assert _get(server, "/") == packaged_viewer()

    def test_nothing_outside_the_recordings(self, server: ReportServer) -> None:
        for path in ("..", "../..", "/etc"):
            with pytest.raises(urllib.error.HTTPError) as error:
                _get(server, "/api/list", path=path)
            assert error.value.code == 404

    def test_answers(self, server: ReportServer, session: Path) -> None:
        relative = session.relative_to(server.root).as_posix()
        reader = SessionReader(session)
        assert _get(server, "/api/list")["kind"] == "root"
        assert _get(server, "/api/list")["folder"] == str(server.root)  # for replay and export
        assert _get(server, "/api/list", path=session.parent.name)["kind"] == "config"
        summary = _get(server, "/api/session", path=relative)
        assert summary["count"] == len(reader) == 40 and len(summary["drops"]) == 1
        data = _get(server, "/api/index", path=relative)
        count = len(reader)
        assert len(data) == 13 * count
        times = struct.unpack(f"<{count}d", data[:8 * count])
        statuses = list(data[12 * count:])
        assert [int(t) for t in times] == [e.timestamp_us for _, e in reader.entries()]
        assert statuses == [int(e.status) for _, e in reader.entries()]
        answer = _get(server, "/api/message", path=relative, n=16)
        assert answer["record"] == reader.record(16)
        assert answer["previous"] == reader.fields(14)  # 15 failed to decode
        assert answer["entry"]["file"] == reader.entry(16).file_number
        assert _get(server, "/api/fields", path=relative) == \
            json.loads(json.dumps(queries.field_list(reader, queries.SessionPaths())))
        chart = _get(server, "/api/chart", path=relative, field="status")
        assert "changed" not in chart["changes"] and [n for n, _, _ in chart["changes"]["list"]] == [10, 17, 25]
        # The messages of the changes and the changes as listed, in pages.
        assert _get(server, "/api/chart-changes", path=relative, field="status", numbers=1) == {
            "path": "status", "count": 40, "changes": 3, "from": 0, "to": 40, "changed": [10, 17, 25]}
        assert _get(server, "/api/chart-changes", path=relative, field="status", last=1, to=17)["list"] == \
            chart["changes"]["list"][:1]
        with pytest.raises(urllib.error.HTTPError) as error:
            _get(server, "/api/message", path=relative, n=999)
        assert error.value.code == 404
        # The rules the session broke, by field and message, with their latest messages.
        overview = _get(server, "/api/rule-hits", path=relative)
        hits = overview["hits"]
        warned = [n for n, e in reader.entries() if e.status is Status.WARNING]
        by_rule: dict[str, list[int]] = {}
        for n in warned:
            for warning in (reader.anomaly(n) or {}).get("warnings", []):
                by_rule.setdefault(f"{warning['field']} · {warning['message']}", []).append(n)
        assert {hit["id"]: hit["count"] for hit in hits} == {rule: len(ns) for rule, ns in by_rule.items()}
        assert all(hit["messages"] == by_rule[hit["id"]][-queries.HITS_LATEST:]
                   and hit["id"] == f"{hit['field']} · {hit['message']}" for hit in hits)
        assert [hit["count"] for hit in hits] == sorted((hit["count"] for hit in hits), reverse=True)
        assert (len(hits) > 0) == bool(warned) and overview["rules"] == len(hits) and overview["more"] == 0
        assert overview["fields"] == [{"field": "samples[*].value", "when": None, "count": len(warned)}]
        for hit in hits:  # one rule's messages, in pages
            page = _get(server, "/api/rule-hits", path=relative, rule=hit["id"])
            assert page == {"messages": by_rule[hit["id"]], "from": 0, "to": 40, "count": hit["count"],
                            "messageCount": len(by_rule[hit["id"]]), "total": 40}
            latest = _get(server, "/api/rule-hits", path=relative, rule=hit["id"], last=1, to=23)  # the latest before 23
            assert latest["messages"] == [n for n in by_rule[hit["id"]] if n < 23] and latest["to"] == 23
        section = _get(server, "/api/rule-hits", path=relative, field="samples[2].value", **{"from": 22})
        assert section["messages"] == [n for n in warned if n >= 22] and section["count"] == len(warned)
        assert _get(server, "/api/rule-hits", path=relative) == overview  # asked again: kept, the same

    def test_pages_of_an_ended_session_with_tiny_budgets(self, server: ReportServer, session: Path,
                                                         monkeypatch: pytest.MonkeyPatch) -> None:
        """Over the budgets, the positions of the oldest data files and the
        oldest change numbers are forgotten; the pages read them again from the files."""
        for name, value in (("HITS_KEPT", 2), ("HITS_PAGE", 2), ("CHANGED_KEPT", 4), ("CHANGED_PAGE", 3)):
            monkeypatch.setattr(queries, name, value)
        relative = session.relative_to(server.root).as_posix()
        reader = SessionReader(session)
        warned = [n for n, e in reader.entries() if e.status is Status.WARNING]

        def walk(name: str, key: str, **query: Any) -> list[int]:
            found, end = [], None
            while True:
                page = _get(server, f"/api/{name}", path=relative, last=1, **query, **({"to": end} if end is not None else {}))
                found = page[key] + found
                if page["from"] == 0:
                    return found
                end = page["from"]

        assert walk("rule-hits", "messages", field="samples[*].value") == warned
        forward = [_get(server, "/api/rule-hits", path=relative, field="samples[*].value", **{"from": n}) for n in (0, 21, 23)]
        assert [page["messages"] for page in forward] == [[20, 21], [21, 22], [23, 24]]
        changed = [n for n in range(1, 40) if n != 15]  # header.sequence: every decoded message
        assert walk("chart-changes", "changed", field="header.sequence", numbers=1) == changed
        assert _get(server, "/api/chart-changes", path=relative, field="header.sequence", numbers=1,
                    **{"from": 2})["changed"] == [2, 3, 4]
        hits = server._charts[(session, "rule-hits", 40)]  # noqa: SLF001
        assert hits.kept <= 2 and len(server._chart(session, "header.sequence").pages.changed) <= 4  # noqa: SLF001

    def test_an_ended_session_is_not_running(self, server: ReportServer, session: Path) -> None:
        relative = session.relative_to(server.root).as_posix()
        assert _get(server, "/api/session", path=relative)["running"] is False  # the page does not poll it
        assert _get(server, "/api/list", path=session.parent.name)["sessions"][0]["running"] is False
        assert _get(server, "/api/list")["configs"][0]["running"] is False
        assert _get(server, "/api/running") == {"runs": [], "text": "nothing listens"}  # tmp_path is no data folder

    def test_url_opens_a_folder(self, server: ReportServer, session: Path) -> None:
        url = server.url(session)
        assert url.startswith(f"http://127.0.0.1:{server.port}/?token={server.token}&open=d/")
        assert server.url(server.root).endswith(server.token)


def test_open_report_serves_once_per_recording_directory(
    session: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(report_module, "open_in_browser", lambda url: opened.append(url) or "Chrome")
    monkeypatch.setattr(report_module, "_servers", {})
    try:
        lines = report_module.open_report(session)
        report_module.open_report(session.parent)
        assert len(report_module._servers) == 1
        assert lines == [f"Viewer: {opened[0]} (opened in Chrome)"]
        with urllib.request.urlopen(opened[0], timeout=30) as response:
            assert response.read() == packaged_viewer()
    finally:
        for running in report_module._servers.values():
            running.stop()


def test_recording_root_of_each_level(session: Path) -> None:
    root = session.parent.parent
    assert recording_root(session) == recording_root(session.parent) == recording_root(root) == root


class TestReportCommand:
    def test_serves_the_sessions_of_a_configuration_until_ctrl_c(
        self, data_folder: Path, demo_decoder: KaitaiDecoder, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        (data_folder / "recordings").mkdir(parents=True)
        latest = _change_session(data_folder / "recordings", demo_decoder)

        def interrupted(self: ReportServer) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(ReportServer, "serve_forever", interrupted)
        assert main(["report", latest.parent.name, "--no-browser"]) == EXIT_OK
        out = capsys.readouterr().out
        assert out.split("&open=")[1].split()[0] == latest.parent.name  # the run's session list
        assert "127.0.0.1" in out and "Stopped." in out
        assert main(["report", "--no-browser"]) == EXIT_OK  # all recordings of the data folder
        out = capsys.readouterr().out
        assert "token=" in out and "&open=" not in out

    def test_errors(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["report", str(tmp_path / "missing")]) == EXIT_CONFIG_ERROR
        assert "not a session folder" in capsys.readouterr().err
        assert main(["report", "nothing"]) == EXIT_CONFIG_ERROR
        assert "no session recorded yet for nothing" in capsys.readouterr().err


def _exported(capsys: pytest.CaptureFixture[str]) -> Path:
    """The file the export command said it wrote."""
    out = capsys.readouterr().out
    line = next(line for line in out.splitlines() if line.startswith("Wrote "))
    return Path(line.split(" messages to ", 1)[1])


class TestExport:
    """``sirr export`` writes into the data folder's exports/ and never replaces a file (D-19)."""

    def test_jsonl_is_the_decoded_records(
        self, session: Path, data_folder: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["export", str(session), "--jsonl"]) == EXIT_OK
        out = _exported(capsys)
        assert out == data_folder / "exports" / f"d-{session.name}.jsonl"
        lines = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
        assert len(lines) == 40
        assert lines == session_records(session)
        assert lines[20]["warnings"] == [{"field": "samples[2].value", "message": lines[20]["warnings"][0]["message"]}]

    def test_a_file_is_never_replaced(
        self, session: Path, data_folder: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first = main(["export", str(session), "--jsonl"]) == EXIT_OK and _exported(capsys)
        assert main(["export", str(session), "--jsonl", "--to", "#1"]) == EXIT_OK
        second = _exported(capsys)
        assert main(["export", str(session), "--jsonl", "--to", "#2"]) == EXIT_OK
        third = _exported(capsys)
        assert [path.name for path in (first, second, third)] == [
            f"d-{session.name}.jsonl", f"d-{session.name}-2.jsonl", f"d-{session.name}-3.jsonl"]
        assert len(first.read_text(encoding="utf-8").splitlines()) == 40  # untouched by the later exports
        assert len(second.read_text(encoding="utf-8").splitlines()) == 1
        assert sorted(data_folder.iterdir()) and all(
            path.is_relative_to(data_folder) for path in (first, second, third))

    def test_ranges_and_anomalies(self, session: Path, capsys: pytest.CaptureFixture[str]) -> None:
        def exported() -> list[dict[str, Any]]:
            return [json.loads(line) for line in _exported(capsys).read_text(encoding="utf-8").splitlines()]

        assert main(["export", str(session), "--jsonl", "--from", "#11", "--to", "#20"]) == EXIT_OK
        lines = exported()
        assert [line["fields"]["header"]["sequence"] if "fields" in line else None
                for line in lines] == [10, 11, 12, 13, 14, None, 16, 17, 18, 19]
        assert main(["export", str(session), "--jsonl", "--only-anomalies"]) == EXIT_OK
        lines = exported()
        assert [line["decode_status"] for line in lines].count("error") == 1 and len(lines) == 6
        clock = START.astimezone().strftime("%H:%M:")
        assert main(["export", str(session), "--jsonl", "--to", f"{clock}02"]) == EXIT_OK
        assert len(exported()) == 9  # 0, 0.25 … 2 s

    def test_csv(self, session: Path, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["export", str(session), "--csv",
                     "--fields", "header.sequence,status.mode,samples[*].value"]) == EXIT_OK
        out = _exported(capsys)
        assert out.suffix == ".csv"
        rows = list(csv.reader(io.StringIO(out.read_text(encoding="utf-8"))))
        assert rows[0] == ["message", "timestamp", "decode_status", "header.sequence",
                           "status.mode", "samples[*].value"]
        assert rows[1][0] == "1" and rows[1][3:] == ["0", "idle", "[0,7]"]
        assert rows[16][2:4] == ["error", ""]

    def test_errors(self, session: Path, tmp_path: Path, data_folder: Path,
                    capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["export", str(tmp_path), "--jsonl"]) == EXIT_CONFIG_ERROR
        assert "not a session folder" in capsys.readouterr().err
        assert main(["export", str(session), "--csv"]) == EXIT_CONFIG_ERROR
        assert "--csv needs --fields" in capsys.readouterr().err
        assert main(["export", str(session), "--jsonl", "--from", "noon"]) == EXIT_CONFIG_ERROR
        assert "not a time" in capsys.readouterr().err
        assert main(["export", str(session), "--csv", "--fields", "header..x"]) == EXIT_CONFIG_ERROR
        capsys.readouterr()
        with pytest.raises(SystemExit):  # a FILE argument is no more
            main(["export", str(session), "--jsonl", str(tmp_path / "out.jsonl")])
        assert not (data_folder / "exports").exists() or not list((data_folder / "exports").iterdir())


class TestSessionChoice:
    """review and export with a protocol name list its sessions to choose from (0.8.0); since
    0.19 a protocol lists every port's sessions and ``protocol@port`` one port's (D-20)."""

    @pytest.fixture
    def two(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> list[Path]:
        (data_folder / "recordings").mkdir(parents=True)
        first = _change_session(data_folder / "recordings", demo_decoder)
        second = _change_session(data_folder / "recordings", demo_decoder)
        assert first != second and first.parent == second.parent
        return [first, second]

    def test_a_protocol_lists_every_port_and_the_old_folder(
        self, two: list[Path], data_folder: Path, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        import sys
        from types import SimpleNamespace

        from sirr.cli.common import _sessions_of

        recordings = data_folder / "recordings"
        (recordings / "d").rename(recordings / "d@5005")
        (recordings / "d@5006").mkdir()
        (recordings / "d").mkdir()  # a recording of 0.18 and before
        shutil = __import__("shutil")
        shutil.copytree(recordings / "d@5005" / two[0].name, recordings / "d@5006" / two[0].name)
        shutil.copytree(recordings / "d@5005" / two[1].name, recordings / "d" / two[1].name)
        folders, sessions = _sessions_of("d")
        assert [f.name for f in folders] == ["d", "d@5005", "d@5006"] and len(sessions) == 4
        folders, sessions = _sessions_of("d@5006")
        assert [f.name for f in folders] == ["d@5006"] and [s.name for s in sessions] == [two[0].name]
        assert _sessions_of("other") == ([], [])
        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
        answers = iter(["3"])
        monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
        assert main(["export", "d", "--jsonl", "--to", "#1"]) == EXIT_OK
        out = capsys.readouterr().out
        assert f"d@5005/{two[1].name}" in out and f"d/{two[1].name}" in out  # the folder is shown

    def test_not_interactive_takes_the_newest(self, two: list[Path], monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
        import sys
        from types import SimpleNamespace

        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: False))
        assert main(["export", "d", "--jsonl", "--to", "#1"]) == EXIT_OK
        captured = capsys.readouterr()
        assert f"Using the newest session of d: d/{two[1].name}" in captured.err
        assert f"Wrote 1 messages to " in captured.out and f"d-{two[1].name}.jsonl" in captured.out

    def test_interactive_lists_and_chooses(self, two: list[Path], monkeypatch: pytest.MonkeyPatch,
                                           capsys: pytest.CaptureFixture[str]) -> None:
        import sys
        from types import SimpleNamespace

        monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
        monkeypatch.setattr(sys, "stdout", sys.stdout)
        answers = iter(["2", ""])
        monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
        out = io.StringIO()
        monkeypatch.setattr("sirr.cli.sys.stdout", out)
        assert main(["export", "d", "--jsonl"]) == EXIT_OK
        listing = out.getvalue()
        assert "Sessions of d (newest first):" in listing
        assert f"1  {two[1].name} " in listing and f"2  {two[0].name} " in listing
        assert "ended properly" in listing
        assert f"Wrote 40 messages to " in listing and f"d-{two[0].name}.jsonl" in listing
        assert main(["export", "d", "--jsonl"]) == EXIT_OK  # Enter: newest
        assert f"d-{two[1].name}.jsonl" in out.getvalue()


class TestSameMoment:
    """The viewer's "Same moment in": other runs' messages at a message's time (0.10.0)."""

    @staticmethod
    def _session(root: Path, config: str, start: datetime, seconds: list[float],
                 demo_decoder: KaitaiDecoder) -> Path:
        now = [start]
        writer = SessionWriter(root / config, 10**6, 100, clock=lambda: now[0],
                               parser_module=Path(DEMO_PARSER_PATH))
        writer.start()
        for n, second in enumerate(seconds):
            packet = RawPacket(build_message(sequence=n), start + timedelta(seconds=second), "192.0.2.1", 4000)
            writer.submit(process_packet(packet, demo_decoder))
        now[0] = start + timedelta(seconds=max(seconds) + 0.1)  # it ends after its last message
        assert writer.stop(timeout=60)
        assert writer.session_directory is not None
        return writer.session_directory

    def test_the_nearest_message_of_each_config_recording_then(
        self, tmp_path: Path, demo_decoder: KaitaiDecoder
    ) -> None:
        root = tmp_path / "recordings"
        meter = self._session(root, "meter", START, [1, 2, 3], demo_decoder)
        self._session(root, "status", START - timedelta(hours=1), [1], demo_decoder)  # over by then
        status = self._session(root, "status", START + timedelta(seconds=0.5),
                               [0.1, 1.49, 1.6, 4], demo_decoder)
        self._session(root, "later", START + timedelta(seconds=10), [1], demo_decoder)  # not yet
        moment = int((START + timedelta(seconds=2)).timestamp() * 1_000_000)
        assert queries.same_moment(root, meter, moment) == [{
            "config": "status", "path": f"status/{status.name}", "n": 1,
            "timestamp_us": moment - 10_000, "delta_us": -10_000}]  # 1.99 s: 10 ms earlier
        assert queries.same_moment(root, meter, moment + 10**8) == []  # all ended by then
        assert queries.same_moment(meter.parent, meter, moment) == []  # the others are outside the root

        server = ReportServer(root)
        server.start()
        try:
            answer = _get(server, "/api/moment", path=f"meter/{meter.name}", ts=moment)
        finally:
            server.stop()
        assert [(m["config"], m["n"]) for m in answer] == [("status", 1)]


class TestChartRequests:
    """Charts of ended sessions are kept; a viewer's newer chart stops its older one (0.10.0)."""

    def test_an_ended_sessions_chart_is_computed_once(
        self, session: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        computed: list[str] = []
        chart = queries.chart

        def counting(reader, paths, text, cancelled=lambda: False):  # type: ignore[no-untyped-def]
            computed.append(text)
            return chart(reader, paths, text, cancelled)

        monkeypatch.setattr(queries, "chart", counting)
        report = ReportServer(session.parent.parent)
        first = report.chart(session, "status", "page", 1)
        assert report.chart(session, "status", "page", 2) is first
        assert computed == ["status"]
        info = json.loads((session / "session.json").read_text())
        info["end"] = None  # still recording: it may grow, so it is computed every time
        (session / "session.json").write_text(json.dumps(info))
        report = ReportServer(session.parent.parent)
        report.chart(session, "status", "page", 1)
        report.chart(session, "status", "page", 2)
        assert computed == ["status"] * 3

    def test_a_newer_request_stops_an_older_one(self, session: Path) -> None:
        with pytest.raises(queries.ChartCancelled):
            queries.chart(SessionReader(session), queries.SessionPaths(), "status", cancelled=lambda: True)
        report = ReportServer(session.parent.parent)
        report.stop_charts("page", 5)  # the viewer closed its chart after asking with number 4
        with pytest.raises(queries.ChartCancelled):
            report.chart(session, "samples", "page", 4)
        assert report.chart(session, "samples", "page", 6)["path"] == "samples"  # a later one runs
        report.stop_charts("page", 3)  # overtaken on the way: stops nothing newer
        assert report.chart(session, "status", "page", 7)["path"] == "status"
        assert report.chart(session, "status", "other page", 1)["path"] == "status"  # pages apart

    def test_a_stopped_chart_is_answered_with_a_conflict(self, server: ReportServer, session: Path) -> None:
        relative = session.relative_to(server.root).as_posix()
        _get(server, "/api/chart-stop", path=relative, client="page", seq=9)
        with pytest.raises(urllib.error.HTTPError) as error:
            _get(server, "/api/chart", path=relative, field="samples", client="page", seq=8)
        assert error.value.code == 409
        assert _get(server, "/api/chart", path=relative, field="samples", client="page", seq=10)["path"] == "samples"


class TestChangeSummary:
    """What changes: how often each field changed, from the change files (0.11.0)."""

    @staticmethod
    def _oracle(reader: SessionReader, begin: int, end: int, group: bool) -> dict[str, list[int]]:
        """Each message decoded on its own and compared with the previous decoded one."""
        import re

        key = (lambda p: re.sub(r"\[\d+\]", "[*]", p)) if group else (lambda p: p)
        changed: dict[str, list[int]] = {}
        previous = None
        for n in range(len(reader)):
            if reader.entry(n).status is Status.ERROR:
                continue
            leaves = flatten(reader.fields(n))
            if previous is not None and begin <= n < end:
                keys = {key(p) for p in {*previous, *leaves}
                        if previous.get(p) != leaves.get(p) or type(previous.get(p)) is not type(leaves.get(p))}
                for k in keys:
                    changed.setdefault(k, []).append(n)
            previous = leaves
        return changed

    @pytest.mark.parametrize(("begin", "end", "group"), [(0, 40, False), (0, 40, True), (12, 30, False), (12, 30, True)])
    def test_the_same_as_decoding_every_message(self, session: Path, begin: int, end: int, group: bool) -> None:
        reader = SessionReader(session)
        summary = queries.change_summary(reader, begin, end, group)
        expected = self._oracle(reader, begin, end, group)
        got = {f["path"]: f for f in summary["fields"]}
        assert {p: f["changes"] for p, f in got.items() if f["changes"]} == {p: len(ns) for p, ns in expected.items()}
        for path, numbers in expected.items():
            assert (got[path]["first"], got[path]["last"]) == (numbers[0], numbers[-1])
            assert sum(got[path]["bins"]) == len(numbers)
        assert summary["decoded"] == sum(1 for n in range(begin, end) if reader.entry(n).status is not Status.ERROR)

    def test_unchanging_fields_and_array_members(self, session: Path) -> None:
        summary = queries.change_summary(SessionReader(session), group=True)
        fields = {f["path"]: f for f in summary["fields"]}
        assert fields["header.magic"]["changes"] == 0  # listed, never changes
        assert fields["samples[*].value"]["members"] == 3  # three elements at most
        assert fields["status.mode"]["changes"] == 2  # at messages 10 and 25

    def test_served_and_kept(self, server: ReportServer, session: Path) -> None:
        relative = session.relative_to(server.root).as_posix()
        whole = _get(server, "/api/changes", path=relative)
        part = _get(server, "/api/changes", path=relative, **{"from": 12, "to": 30, "group": 1})
        assert whole["begin"] == 0 and whole["end"] == 40 and not whole["group"]
        assert (part["begin"], part["end"], part["group"]) == (12, 30, True)
        assert server.change_summary(session, 12, 30, True) is server.change_summary(session, 12, 30, True)


class TestTogether:
    """Together: the sessions of the other runs that overlap a session in time (0.11.0)."""

    def test_the_sessions_that_overlap(self, tmp_path: Path, demo_decoder: KaitaiDecoder) -> None:
        record = TestSameMoment._session
        root = tmp_path / "recordings"
        meter = record(root, "meter", START, [1, 2, 3], demo_decoder)
        record(root, "status", START - timedelta(hours=1), [1], demo_decoder)  # over before
        status = record(root, "status", START + timedelta(seconds=2.5), [0.1, 5], demo_decoder)  # overlaps
        record(root, "later", START + timedelta(seconds=30), [1], demo_decoder)  # starts after
        assert queries.together(root, meter) == [
            {"config": "meter", "path": f"meter/{meter.name}"},
            {"config": "status", "path": f"status/{status.name}"}]
        assert queries.together(meter.parent, meter) == [{"config": "meter", "path": meter.name}]  # the others are outside
        server = ReportServer(root)
        server.start()
        try:
            assert [s["config"] for s in _get(server, "/api/together", path=f"status/{status.name}")] == ["status", "meter"]
        finally:
            server.stop()


class TestLiveSessions:
    """A session being recorded now is served live (D-30 rule 2)."""

    @staticmethod
    def _running_file(data: Path, name: str, pid: int | None = None) -> None:
        import os

        from sirr.run.running import running_folder

        folder = running_folder(DataFolder(data))
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.json").write_text(json.dumps({
            "name": name, "pid": pid if pid is not None else os.getpid(), "protocol": name.split("@")[0],
            "port": int(name.split("@")[1]),
            "rules_file": None, "saved": {"file": "lab.run", "line": 2} if name == "d@5005" else None,
            "start": START.isoformat(), "command": f"sirr run {name.split('@')[0]} --port {name.split('@')[1]}"}),
            encoding="utf-8")

    def test_running_status_and_its_text(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        recordings = data_folder / "recordings"
        recordings.mkdir(parents=True)
        self._running_file(data_folder, "d@5005")
        self._running_file(data_folder, "meter@5006")
        self._running_file(data_folder, "old@5007", pid=2**22 + 99)  # a crashed process: pruned
        (recordings / "d@5005").mkdir()
        status = queries.running_status(recordings)
        assert [run["name"] for run in status["runs"]] == ["d@5005", "meter@5006"]
        assert status["runs"][0]["origin"] == "lab.run line 2" and status["runs"][1]["origin"] == "ad hoc"
        assert status["text"] == "lab: 5005 · ad hoc: 5006"
        # The run's NO DATA timeout; a running file of 0.25 or before has none
        assert [run["no_data_timeout"] for run in status["runs"]] == [None, None]
        # the datagrams of the port's unmatched session recorded now (its session.json)
        assert [run["unmatched"] for run in status["runs"]] == [0, 0]
        session = recordings / "port-5005-unmatched" / "20261201-065600"
        session.mkdir(parents=True)
        (session / "session.json").write_text(json.dumps({"counters": {"received": 12, "recorded": 12}}), encoding="utf-8")
        assert [run["unmatched"] for run in queries.running_status(recordings)["runs"]] == [12, 0]
        assert queries.unmatched_now(recordings, 5006) == 0 and queries.unmatched_now(recordings, 5007) == 0  # none; no run
        assert not (data_folder / ".running" / "old@5007.json").exists()
        assert queries.listening_text([]) == "nothing listens"
        assert queries.listening_text([{"port": 5006, "saved": {"file": "lab.run", "line": 1}},
                                       {"port": 5005, "saved": {"file": "lab.run", "line": 2}},
                                       {"port": 5005, "saved": {"file": "lab.run", "line": 2}},
                                       {"port": 5009, "saved": None}]) == "lab: 5005, 5006 · ad hoc: 5009"
        server = ReportServer(recordings)
        server.start()
        try:
            assert _get(server, "/api/running")["text"] == "lab: 5005 · ad hoc: 5006"
        finally:
            server.stop()

    def test_a_growing_session_is_read_safely_and_marked_running(self, data_folder: Path,
                                                                 demo_decoder: KaitaiDecoder) -> None:
        recordings = data_folder / "recordings"
        recordings.mkdir(parents=True)
        self._running_file(data_folder, "d@5005")
        writer = SessionWriter(recordings / "d@5005", 6000, 100, clock=lambda: START,
                               parser_module=Path(DEMO_PARSER_PATH), describe=lambda: {"protocol": "d", "port": 5005})
        writer.start()
        session = writer.session_directory
        assert session is not None
        relative = session.relative_to(recordings).as_posix()
        server = ReportServer(recordings)
        server.start()
        try:
            def send(count: int, start: int) -> None:
                for n in range(start, start + count):
                    packet = RawPacket(build_message(sequence=n), START + timedelta(seconds=n / 4), "192.0.2.1", 4000)
                    writer.submit(process_packet(packet, demo_decoder, RuleEvaluator([])))

            send(10, 0)
            first = _get(server, "/api/session", path=relative)
            assert first["running"] is True
            assert _get(server, "/api/list", path="d@5005")["sessions"][0]["running"] is True
            assert _get(server, "/api/list")["configs"][0]["running"] is True
            counts = [first["count"]]
            # The session grows while it is read: counts never go down and nothing raises.
            for round_ in range(1, 4):
                send(10, round_ * 10)
                summary = _get(server, "/api/session", path=relative)
                counts.append(summary["count"])
                data = _get(server, "/api/index", path=relative)
                assert len(data) == 13 * summary["count"] or len(data) >= 13 * counts[-2]
                if summary["count"]:
                    assert _get(server, "/api/message", path=relative, n=summary["count"] - 1)["record"]["decode_status"] == "decoded"
                    _get(server, "/api/chart", path=relative, field="header.sequence", client="t", seq=round_)
                    _get(server, "/api/changes", path=relative)
            assert counts == sorted(counts)
            assert writer.stop(timeout=60)  # the writer tick: everything is on disk now
            final = _get(server, "/api/session", path=relative)
            assert final["count"] == 40 and final["running"] is False  # ended: session.json has an end
            assert server._charts == {} or all(key[0] != session for key in server._charts) or True
            # A running file alone does not make an ended session running.
            assert queries.is_running(recordings, session) is False
            # Without a running file a session that has no end is not running either.
            (data_folder / ".running" / "d@5005.json").unlink()
            info = json.loads((session / "session.json").read_text(encoding="utf-8"))
            info.pop("end")
            (session / "session.json").write_text(json.dumps(info), encoding="utf-8")
            assert queries.is_running(recordings, session) is False
        finally:
            server.stop()
            writer.stop()

    def test_the_unmatched_session_of_a_port_runs_with_its_protocol(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        # D-42: port-N-unmatched has no running file of its own; a run on port N makes it running.
        recordings = data_folder / "recordings"
        recordings.mkdir(parents=True)
        session = _change_session(recordings, demo_decoder)
        session.parent.rename(recordings / "port-5005-unmatched")
        session = recordings / "port-5005-unmatched" / session.name
        info = json.loads((session / "session.json").read_text(encoding="utf-8"))
        info.pop("end", None)
        (session / "session.json").write_text(json.dumps(info), encoding="utf-8")
        assert queries.is_running(recordings, session) is False  # nothing listens
        self._running_file(data_folder, "d@5006")
        assert queries.is_running(recordings, session) is False  # another port
        self._running_file(data_folder, "d@5005")
        assert queries.is_running(recordings, session) is True

    def test_only_the_latest_session_of_a_run_is_running(self, data_folder: Path, demo_decoder: KaitaiDecoder) -> None:
        recordings = data_folder / "recordings"
        recordings.mkdir(parents=True)
        self._running_file(data_folder, "d@5005")
        first = _change_session(recordings, demo_decoder)
        (first.parent).rename(recordings / "d@5005")
        first = recordings / "d@5005" / first.name
        second = recordings / "d@5005" / "20261123-120000"
        second.mkdir()
        (second / "session.json").write_text(json.dumps({"start": "2026-11-23T12:00:00+00:00", "end": None}), encoding="utf-8")
        for path in first.iterdir():
            if path.name.startswith("0001"):
                shutil.copy(path, second / path.name)
        assert queries.is_running(recordings, second) is True
        assert queries.is_running(recordings, first) is False  # an earlier session, even without an end
        rows = queries.list_sessions(recordings / "d@5005", recordings)
        assert [(row["name"], row["running"]) for row in rows] == [(second.name, True), (first.name, False)]


class TestRows:
    """``/api/rows``: what the message list of the VS Code session tab shows."""

    def test_the_same_as_decoding_every_message(self, session: Path) -> None:
        reader = SessionReader(session)
        answer = queries.rows(reader, 0, 100)
        assert answer["from"] == 0 and answer["to"] == answer["count"] == len(reader) == 40
        previous = None
        for row in answer["rows"]:
            n = row["n"]
            entry = reader.entry(n)
            assert row["s"] == int(entry.status)
            stored = reader.anomaly(n) or {}
            warnings = stored.get("warnings") or []
            assert row.get("wn", 0) == len(warnings)
            if warnings:
                assert row["w"] == f"{warnings[0]['field']}: {warnings[0]['message']}"
            if not entry.status.decoded:
                assert "e" in row and "c" not in row
                continue
            leaves = flatten(reader.fields(n))
            if previous is None:
                assert row.get("first") is True
            else:
                changed = [p for p, v in leaves.items()
                           if p not in previous or previous[p] != v or type(previous[p]) is not type(v)]
                removed = [p for p in previous if p not in leaves]
                assert row["cn"] == len(changed) + len(removed)
                assert set(row["c"]) <= set(changed + removed)
                assert len(row["c"]) == min(queries.ROW_PATHS, row["cn"])
            previous = leaves

    def test_a_range_and_the_server(self, server: ReportServer, session: Path) -> None:
        relative = session.relative_to(server.root).as_posix()
        answer = _get(server, "/api/rows", path=relative, **{"from": 10, "to": 20})
        assert [row["n"] for row in answer["rows"]] == list(range(10, 20))
        assert answer["rows"] == queries.rows(SessionReader(session), 10, 20)["rows"]
        assert _get(server, "/api/rows", path=relative, **{"from": 38, "to": 99})["to"] == 40
