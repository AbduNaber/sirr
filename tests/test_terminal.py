from __future__ import annotations

import io
import queue
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone

import pytest
from rich.console import Console

from conftest import make_snapshot
from demo_messages import DemoSample, build_message
from sirr.core import MonitorState
from sirr.decoding import KaitaiDecoder, NormalizedStruct, TechnicalError, normalize
from sirr.ui import TerminalMonitor
from sirr.ui.keys import Key, parse_posix_input


def _console(height: int = 40) -> Console:
    return Console(file=io.StringIO(), width=120, height=height, color_system=None, record=True)


def _text(console: Console, monitor: TerminalMonitor, **snapshot: object) -> str:
    console.print(monitor.render(make_snapshot(**snapshot)))
    return console.export_text()


@pytest.fixture
def message(demo_decoder: KaitaiDecoder) -> NormalizedStruct:
    samples = tuple(DemoSample(channel=index, kind=1, value=index) for index in range(20))
    result = demo_decoder.decode(build_message(samples=samples))
    assert result.message is not None
    return normalize(result.message)


def test_header_shows_counters_and_last_packet() -> None:
    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    text = _text(
        console,
        monitor,
        received_count=12,
        decoded_count=10,
        parse_error_count=2,
        dropped_packet_count=1,
        current_rate=48.25,
        last_packet_timestamp=datetime(2026, 1, 2, 3, 4, 5, 678000, tzinfo=timezone.utc),
        last_packet_source=("198.51.100.3", 4000),
        latest_error=TechnicalError("EndOfStreamError", "requested 4 bytes", offset=12),
    )
    assert "RECEIVING" in text and "0.0.0.0:5005" in text
    assert "Received 12" in text and "Decoded 10" in text and "Errors 2" in text
    assert "Dropped 1" in text and "Rate 48.2 msg/s" in text
    assert "from 198.51.100.3:4000" in text
    assert "EndOfStreamError at offset 12: requested 4 bytes" in text
    assert "Waiting for the first decoded message" in text


def test_partial_message_is_marked(demo_decoder: KaitaiDecoder) -> None:
    result = demo_decoder.decode(build_message(sequence=7)[:12])
    assert result.partial is not None and result.error is not None
    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    text = _text(console, monitor, latest_message=normalize(result.partial, partial=True),
                 latest_message_partial=True, latest_error=result.error)
    assert "PARTIAL: decoding stopped at header.timestamp_ms" in text
    assert "EndOfStreamError at offset 12 in header.timestamp_ms: requested 8 bytes" in text
    assert next(line for line in text.splitlines() if " sequence " in line).split()[-1] == "7"


def test_no_data_keeps_last_message(message: NormalizedStruct) -> None:
    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    text = _text(console, monitor, no_data=True, latest_message=message)
    assert "NO DATA" in text
    assert "RECEIVING" not in text
    assert "device_name" in text and "'SENSOR01'" in text


def test_fields_enums_bitfields_and_collapsed_arrays(message: NormalizedStruct) -> None:
    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    text = _text(console, monitor, latest_message=message)

    assert "telemetry (1)" in text
    assert "StatusFlags  raw 0x55 = 0b01010101" in text
    assert "running (2)" in text
    assert "▸ samples" in text and "20 items  (collapsed)" in text
    assert "▾ tags" in text
    assert "[19]" not in text


def test_keys_expand_arrays_and_move_cursor(message: NormalizedStruct) -> None:
    console = _console(height=200)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    snapshot = make_snapshot(latest_message=message)
    monitor.render(snapshot)

    monitor.handle_key(Key.EXPAND_ALL)
    console.print(monitor.render(snapshot))
    assert "[19]" in console.export_text()

    monitor.handle_key(Key.COLLAPSE_ALL)
    monitor.handle_key(Key.END)
    console.print(monitor.render(snapshot))
    lines = console.export_text().splitlines()
    assert any(line.startswith("›") and "is_heartbeat" in line for line in lines)


def _cursor_line(console: Console, monitor: TerminalMonitor, **snapshot: object) -> str:
    console.print(monitor.render(make_snapshot(**snapshot)))
    lines = console.export_text().splitlines()
    return next(line for line in lines if line.startswith("›"))


def _demo_message(demo_decoder: KaitaiDecoder, count: int, value: int = 0) -> NormalizedStruct:
    samples = tuple(DemoSample(channel=index, kind=1, value=value) for index in range(count))
    result = demo_decoder.decode(build_message(samples=samples))
    assert result.message is not None
    return normalize(result.message)


def test_tab_jumps_between_expandable_nodes(demo_decoder: KaitaiDecoder) -> None:
    message = _demo_message(demo_decoder, 3)
    console = _console(height=200)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    monitor.render(make_snapshot(latest_message=message))
    visited = []
    for _ in range(10):
        monitor.handle_key(Key.NEXT_NODE)
        words = _cursor_line(console, monitor, latest_message=message).split()
        visited.append(words[2] if words[1] in ("▾", "▸") else words[1])
    # From "header": every structure and array, plain fields skipped, then around.
    assert visited == ["status", "samples", "[0]", "position", "[1]", "position", "[2]",
                       "position", "tags", "header"]
    monitor.handle_key(Key.PREVIOUS_NODE)
    assert "tags" in _cursor_line(console, monitor, latest_message=message)


def test_period_and_comma_jump_between_highlighted_fields(demo_decoder: KaitaiDecoder) -> None:
    # docs/KEYS.md: . and , (Key.NEXT_CHANGE, Key.PREVIOUS_CHANGE); n and N are
    # the anomalies and leave the live view's cursor where it is.
    message = _demo_message(demo_decoder, 20)
    console = _console(height=200)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    snapshot = {"latest_message": message,
                "highlighted_fields": frozenset({("header", "sequence"), ("samples", 5, "value"),
                                                 ("tags",)})}
    monitor.render(make_snapshot(**snapshot))
    assert parse_posix_input(".,") == [Key.NEXT_CHANGE, Key.PREVIOUS_CHANGE]
    for key in (Key.NEXT_ANOMALY, Key.PREVIOUS_ANOMALY):  # free in the live view
        monitor.handle_key(key)
    assert next(line for line in _text(console, monitor, **snapshot).splitlines()
                if line.startswith("›")).split()[1] == "header"
    monitor.handle_key(Key.NEXT_CHANGE)
    assert " sequence " in _cursor_line(console, monitor, **snapshot)
    monitor.handle_key(Key.NEXT_CHANGE)  # the change is inside the collapsed array
    line = _cursor_line(console, monitor, **snapshot)
    assert "samples" in line and "(collapsed)" in line
    monitor.handle_key(Key.NEXT_CHANGE)
    assert "tags" in _cursor_line(console, monitor, **snapshot)
    monitor.handle_key(Key.NEXT_CHANGE)  # wraps around
    assert " sequence " in _cursor_line(console, monitor, **snapshot)
    monitor.handle_key(Key.PREVIOUS_CHANGE)
    assert "tags" in _cursor_line(console, monitor, **snapshot)


def test_period_without_highlighted_fields_shows_a_notice(message: NormalizedStruct) -> None:
    console = _console(height=200)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    monitor.render(make_snapshot(latest_message=message))
    monitor.handle_key(Key.NEXT_CHANGE)
    text = _text(console, monitor, latest_message=message)
    assert "No highlighted field" in text
    assert next(line for line in text.splitlines() if line.startswith("›")).split()[1] == "header"
    monitor.handle_key(Key.DOWN)
    assert "No highlighted field" not in _text(console, monitor, latest_message=message)


def test_cursor_and_expanded_arrays_survive_new_messages(demo_decoder: KaitaiDecoder) -> None:
    console = _console(height=200)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=2, console=console)
    first = _demo_message(demo_decoder, 4, value=1)
    monitor.render(make_snapshot(latest_message=first))
    for _ in range(2):
        monitor.handle_key(Key.NEXT_NODE)  # status, samples
    monitor.handle_key(Key.TOGGLE)  # expand samples despite the threshold
    monitor.render(make_snapshot(latest_message=first))
    for _ in range(5):
        monitor.handle_key(Key.NEXT_NODE)  # [0], position, [1], position, [2]
    assert "[2]" in _cursor_line(console, monitor, latest_message=first)

    second = _demo_message(demo_decoder, 4, value=2)  # same layout, other values
    assert "[2]" in _cursor_line(console, monitor, latest_message=second)
    shorter = _demo_message(demo_decoder, 2, value=3)  # samples[2] is gone
    line = _cursor_line(console, monitor, latest_message=shorter)
    assert "samples" in line and "2 items" in line  # the nearest parent
    longer = _demo_message(demo_decoder, 5, value=4)
    text = _text(console, monitor, latest_message=longer)
    assert "[4]" in text  # still expanded, although above the threshold


def test_viewport_is_limited_to_terminal_height(message: NormalizedStruct) -> None:
    console = _console(height=15)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    monitor.handle_key(Key.EXPAND_ALL)
    text = _text(console, monitor, latest_message=message)
    assert len(text.splitlines()) <= 15
    assert "rows 1-7 of" in text


def test_run_refreshes_until_quit_key() -> None:
    keys: queue.Queue[Key] = queue.Queue()

    @contextmanager
    def key_source() -> Iterator[queue.Queue[Key]]:
        yield keys

    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=console, key_source=key_source)
    state = MonitorState(no_data_timeout=60)
    stop = threading.Event()
    timer = threading.Timer(0.3, keys.put, args=(Key.QUIT,))
    timer.start()
    monitor.run(state, stop, interval=0.05)
    timer.join()

    assert stop.is_set()
    monitor.finish(state.snapshot())
    assert "received=0 decoded=0" in console.export_text()


def test_closed_terminal_ends_the_presentation() -> None:
    from sirr.ui.terminal import TerminalClosedError

    keys: queue.Queue[Key] = queue.Queue()
    keys.put(Key.TERMINAL_CLOSED)

    @contextmanager
    def key_source() -> Iterator[queue.Queue[Key]]:
        yield keys

    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=_console(), key_source=key_source)
    with pytest.raises(TerminalClosedError) as exc_info:
        monitor.run(MonitorState(no_data_timeout=60), threading.Event(), interval=10.0)
    assert isinstance(exc_info.value, OSError)  # handled like any vanished-output failure


def test_key_presses_do_not_advance_highlight_expiration() -> None:
    keys: queue.Queue[Key] = queue.Queue()

    @contextmanager
    def key_source() -> Iterator[queue.Queue[Key]]:
        yield keys

    class CountingState(MonitorState):
        refreshes = 0

        def refresh(self):  # type: ignore[no-untyped-def]
            CountingState.refreshes += 1
            return super().refresh()

    for _ in range(50):
        keys.put(Key.DOWN)
    keys.put(Key.QUIT)
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=_console(), key_source=key_source)
    monitor.run(CountingState(no_data_timeout=60), threading.Event(), interval=10.0)
    assert CountingState.refreshes == 1


def test_highlighted_fields_are_rendered_with_highlight_style(message: NormalizedStruct) -> None:
    console = Console(file=io.StringIO(), width=120, height=60, color_system="standard", record=True)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    highlighted = frozenset({("header", "sequence"), ("samples", 3, "value")})
    console.print(monitor.render(make_snapshot(latest_message=message, highlighted_fields=highlighted)))
    lines = console.export_text(styles=True).splitlines()

    def styled(label: str) -> str:
        return next(line for line in lines if f" {label} " in line or f"{label}\x1b" in line)

    yellow_background = "43m"
    assert yellow_background in styled("sequence")
    assert yellow_background in styled("samples")  # collapsed array hiding a change
    assert yellow_background not in styled("version")
    assert yellow_background not in styled("tags")


def test_warnings_and_recording_status(message: NormalizedStruct) -> None:
    from pathlib import Path

    from sirr.core import FieldWarning, RecordingStatus

    console = Console(file=io.StringIO(), width=200, height=60, color_system=None, record=True)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    text = _text(
        console,
        monitor,
        latest_message=message,
        warned_message_count=4,
        latest_warnings=(
            FieldWarning(("header", "version"), "2: expected 3"),
            FieldWarning((), "rule evaluation failed: RuntimeError: boom"),
        ),
        recording=RecordingStatus(
            written_count=120,
            dropped_count=2,
            failed_count=3,
            error_count=1,
            removed_count=4,
            latest_error="OSError: [Errno 28] No space left on device",
            current_file=Path("/data/recordings/a/20261104-031742/0003.jsonl"),
        ),
    )
    assert "Warnings 4" in text
    assert "2 warnings: rule evaluation failed: RuntimeError: boom" in text
    version_line = next(line for line in text.splitlines() if " version " in line)
    assert "! 2: expected 3" in version_line
    assert "Recording on   Written 120   Dropped 2   Failed 3   Errors 1   Removed 4" in text
    assert (
        "Last error: OSError: [Errno 28] No space left on device"
        "   20261104-031742/0003.jsonl"
    ) in text


def test_recording_off() -> None:
    console = _console()
    text = _text(console, TerminalMonitor("0.0.0.0:5005", 16, console=console))
    assert "Recording off" in text


def test_unmatched_rules_are_shown_as_information(message: NormalizedStruct) -> None:
    console = _console(height=15)
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    monitor.handle_key(Key.EXPAND_ALL)
    text = _text(console, monitor, latest_message=message, unmatched_rules=("header.verison",))
    assert "Rules without a matching field in any message so far: header.verison" in text
    # The extra header line shrinks the field table, so the screen still fits.
    assert len(text.splitlines()) <= 15
    assert "rows 1-6 of" in text


def test_no_unmatched_rules_line_when_all_rules_matched(message: NormalizedStruct) -> None:
    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", collapse_threshold=16, console=console)
    assert "Rules without" not in _text(console, monitor, latest_message=message)


def test_several_configs_one_shown_at_a_time(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """``sirr run meter status``: a line with every run, 1-9 choose the one shown (0.10.0)."""
    from conftest import make_snapshot as snapshot
    from sirr.ui.terminal import EMPTY_SESSION_NOTICE, SWITCH_FAILED_NOTICE

    switched: list[list[object]] = []

    def switch_all() -> list[object]:
        return switched.pop(0)

    console = _console()
    monitor = TerminalMonitor("", 16, console=console, switch_sessions=switch_all,
                              channels=[("meter", "0.0.0.0:5005"), ("status", "0.0.0.0:5006")])
    monitor._snapshots = [snapshot(current_rate=200.0),  # noqa: SLF001
                          snapshot(no_data=True, warned_message_count=3, parse_error_count=2)]
    console.print(monitor.render(monitor._snapshots[0]))  # noqa: SLF001
    text = console.export_text()
    assert " 1 meter  ● 200/s" in text and " 2 status  ○ NO DATA  ⚠ 3  ✗ 2" in text
    assert "0.0.0.0:5005" in text and "1-9 run" in text

    monitor.handle_key(Key.CONFIG_2)
    assert monitor.current_config == 1
    monitor.handle_key(Key.CONFIG_5)  # there is no fifth config
    assert monitor.current_config == 1
    monitor.handle_key(Key.NEXT_CONFIG)  # 0: the next run; after the last, the first (D-42)
    assert monitor.current_config == 0
    monitor.handle_key(Key.NEXT_CONFIG)
    assert monitor.current_config == 1
    console.print(monitor.render(monitor._snapshots[1]))  # noqa: SLF001
    assert "0.0.0.0:5006" in console.export_text()

    switched.append([tmp_path / "meter-session", tmp_path / "removed"])  # status's: empty, removed
    monitor.handle_key(Key.SWITCH_SESSION)
    assert not monitor.in_anomaly_mode and monitor._tree.notice == EMPTY_SESSION_NOTICE  # noqa: SLF001
    switched.append([tmp_path / "meter-session", None])
    monitor.handle_key(Key.SWITCH_SESSION)
    assert monitor._tree.notice == SWITCH_FAILED_NOTICE  # noqa: SLF001


def test_one_config_has_no_line_of_configs() -> None:
    console = _console()
    monitor = TerminalMonitor("0.0.0.0:5005", 16, console=console)
    text = _text(console, monitor)
    assert "1-9 run" not in text and " 1 " not in text.splitlines()[0]


def test_the_footer_shows_the_keys_of_the_table() -> None:
    # The live view's help names . and , for the changes, not n/N.
    from sirr.ui.anomalies import ANOMALY_HELP, REVIEW_HELP
    from sirr.ui.terminal import KEY_HELP

    assert "./, next/prev change" in KEY_HELP and "n/N" not in KEY_HELP
    assert "a anomalies of the ended session" in KEY_HELP and "s new session" in KEY_HELP and "save" not in KEY_HELP
    assert "n/N next/prev anomaly" in ANOMALY_HELP and "./, next/prev change" in ANOMALY_HELP
    assert ANOMALY_HELP.endswith("a/q back to live") and REVIEW_HELP.endswith("q quit")
