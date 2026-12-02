"""The budgets of the live views.

The report server once read a recorded session from its start for each request, so the
cost of a request grew with the session. These tests hold the budgets of the live views
with the functions of scripts/benchmark_live.py and small sizes. A budget that does not
hold yet is a strict xfail with the change that makes it hold; that change removes the
mark.

The budgets are far above what a development computer needs: a request takes the same
time within a factor of 3 at 2,000 and at 40,000 messages (times below a floor count as
the floor, so that noise on fast requests does not fail them).

A look request is compared by its fastest round: noise (other processes, a slow virtual
machine, a virus scanner after a large write) only adds time, while a request that reads
something that grows with the session pays for it in every round, the fastest too. On a
4-core Windows runner the medians of 5 rounds were up to 13 ms at 40,000 messages against
2 to 3 ms at 2,000, with single rounds of 23 ms, while the same requests of the session with
warnings (larger files, the same code) held; a request reads the same files and runs the
same Python calls at both sizes (about 500 calls and 6 file opens for the index, about 2,000
calls and 8 to 11 opens for a message).
"""

from __future__ import annotations

import os
import statistics
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from benchmark_live import (LOOK, REMOVAL_RATE, REMOVAL_REQUESTS, Bench, RemovalResult, TabsResult, Timing, main,
                            measure_removal, measure_requests, measure_tabs)

pytestmark = pytest.mark.performance

SHORT, LONG = 2000, 40_000
FACTOR = 3.0
FLOOR_MS = 3.0  # times below this count as this
ROUNDS = 15  # timed rounds of each request; a look compares the fastest, the others their medians
RULE_HITS_LIMIT = 64 * 1024
# The chart of one field has CHART_BUCKETS time slices of at most 32 lanes and
# a few series, and lists its latest 500 changes; it does not grow with the session. The
# benchmark's field (samples[3].value, 50 values, a change in every message) answers about
# 250 KB.
CHART_LIMIT = 512 * 1024
PANEL_FLOOR_MS = 10.0  # the chart's answer alone takes a few milliseconds to write
TAB_SESSION = 10_000
# Long enough that a failed request shows: before kept connections, 9 tabs that looked about 11
# times a second with four requests, each on a new connection, had a few connections reset
# in each run of 6 s.
TAB_SECONDS = 6.0
TAB_SHARE = 0.8  # 9 tabs get at least this part of the looks of 1 tab
# On fewer than TAB_CORES processors 9 tabs get at least SMALL_TAB_SHARE: the 9 tab threads (one
# process), the writer and the server share 2 cores with the other test worker (pytest -n auto).
# A 2-vCPU Windows runner once gave 1 tab 8.7 looks/s (of 12.5: the machine was busy) and 9 tabs 6.8
# (0.78), with the same server time for each look (5.0 and 5.3 ms); on Linux with 0.35 of a core,
# 10.2 and 8.6, with 0.2 of a core 10.0 and 2.3, the server time of a look again not larger. A real
# serialisation still fails: the look that read the session again gave 0.38 (4.6 and 12.0), and a
# lock held L ms for each look caps 9 tabs at 1000 / L / 9 looks/s, below 0.6 of 12.5 from L = 15 ms.
SMALL_TAB_SHARE = 0.6
TAB_CORES = 4
# The server's processor time for one look with 9 tabs is at most this many times that with 1 tab
# (a look that does more because more tabs look). Floor for the timer of Windows (15.6 ms ticks).
TAB_CPU_FACTOR = 2.0
TAB_CPU_FLOOR_MS = 1.0

# A session at its disk limit, with about SHORT and LONG messages left, its oldest
# data file removed every 2 s. A request just after a removal costs no more than FACTOR times one
# before it. Floors: a look (/api/live) FLOOR_MS; the Field panel's requests PANEL_FLOOR_MS, as
# their budget by length: just after a removal a chart joins what each data file kept, about
# the work of writing one answer (its slices times its series), a few milliseconds. The index a
# following tab reads at a removal: what came since its last look, not the session: the same
# within FACTOR at SHORT and LONG messages left (floor: the bytes of the messages of one second).
REMOVAL_FLOORS = {"live": FLOOR_MS, "fields": PANEL_FLOOR_MS, "chart": PANEL_FLOOR_MS, "changes": PANEL_FLOOR_MS}
REMOVAL_INDEX_FLOOR = 13 * int(REMOVAL_RATE)

LOOK_REQUESTS = (*LOOK, "rule-hits")
PANEL_REQUESTS = ("fields", "chart", "changes")  # the Field panel and What changes
# What does not hold today: (warnings, request) -> the change that makes it hold.
NOT_YET: dict[tuple[bool, str], str] = {}


@pytest.fixture(scope="module")
def bench(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Bench]:
    with Bench(tmp_path_factory.mktemp("live")) as bench:
        yield bench


@pytest.fixture(scope="module")
def look_timings(bench: Bench) -> dict[tuple[bool, int], dict[str, Timing]]:
    """The look requests at SHORT and LONG messages of one session without warnings and
    one where each message breaks a rule; recorded once for the module."""
    client = bench.client()
    timings = {}
    try:
        for warnings in (False, True):
            recording = bench.recording("warn@5006" if warnings else "demo@5005", warnings=warnings)
            for count in (SHORT, LONG):
                recording.fill(count)
                timings[warnings, count] = measure_requests(client, recording, LOOK_REQUESTS + PANEL_REQUESTS,
                                                            rounds=ROUNDS)
            recording.stop()
    finally:
        client.close()
    return timings


@pytest.fixture(scope="module")
def tabs(bench: Bench) -> dict[int, TabsResult]:
    """1 and 9 live tabs as the extension looks: one /api/live request
    for each look, on a kept connection."""
    recording = bench.recording("tabs@5008")
    try:
        recording.fill(TAB_SESSION)
        return {count: measure_tabs(bench, recording, count, TAB_SECONDS) for count in (1, 9)}
    finally:
        recording.stop()


@pytest.fixture(scope="module")
def removal(bench: Bench) -> dict[int, RemovalResult]:
    """The requests around removals at SHORT and LONG messages left."""
    return {left: measure_removal(bench, left, removals=4, period_seconds=2.0, name=f"removal{left}@5011")
            for left in (SHORT, LONG)}


def _look_cases() -> Iterator[object]:
    for warnings in (False, True):
        for name in LOOK_REQUESTS:
            reason = NOT_YET.get((warnings, name))
            marks = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
            yield pytest.param(warnings, name, marks=marks,
                               id=f"{name}-{'warnings' if warnings else 'no-warnings'}")


@pytest.mark.parametrize(("warnings", "name"), list(_look_cases()))
def test_a_look_request_does_not_grow_with_the_session(
    look_timings: dict[tuple[bool, int], dict[str, Timing]], warnings: bool, name: str
) -> None:
    short, long = (min(look_timings[warnings, count][name].seconds) * 1000 for count in (SHORT, LONG))
    assert max(long, FLOOR_MS) <= FACTOR * max(short, FLOOR_MS), \
        f"{name}: {short:.1f} ms at {SHORT:,} messages, {long:.1f} ms at {LONG:,} (fastest of {ROUNDS})"


def test_the_rule_hits_answer_has_a_limit(look_timings: dict[tuple[bool, int], dict[str, Timing]]) -> None:
    size = look_timings[True, LONG]["rule-hits"].size
    assert size < RULE_HITS_LIMIT, f"rule-hits: {size / 1024:.0f} KB at {LONG:,} messages, each with warnings"


@pytest.mark.parametrize("warnings", [False, True], ids=["no-warnings", "warnings"])
@pytest.mark.parametrize("name", PANEL_REQUESTS)
def test_a_field_panel_request_does_not_grow_with_the_session(
    look_timings: dict[tuple[bool, int], dict[str, Timing]], warnings: bool, name: str
) -> None:
    """The fields, the chart and What changes of a running session count on."""
    short = look_timings[warnings, SHORT][name].median_ms
    long = look_timings[warnings, LONG][name].median_ms
    assert max(long, PANEL_FLOOR_MS) <= FACTOR * max(short, PANEL_FLOOR_MS), \
        f"{name}: {short:.1f} ms at {SHORT:,} messages, {long:.1f} ms at {LONG:,}"


@pytest.mark.parametrize("warnings", [False, True], ids=["no-warnings", "warnings"])
def test_the_chart_answer_has_a_limit(look_timings: dict[tuple[bool, int], dict[str, Timing]], warnings: bool) -> None:
    size = look_timings[warnings, LONG]["chart"].size
    assert size < CHART_LIMIT, f"chart: {size / 1024:.0f} KB at {LONG:,} messages"


@pytest.mark.parametrize("name", REMOVAL_REQUESTS)
def test_a_request_after_a_removal_costs_what_one_before_it_costs(removal: dict[int, RemovalResult], name: str) -> None:
    """Before, a removal counted the fields, What changes and each chart of the
    files left again (40,000 messages left: 73, 183 and 250 ms) and each tab read its whole index
    again (a look of 24 ms, 500 KB)."""
    floor = REMOVAL_FLOORS[name]
    for left, result in removal.items():
        assert result.after[name] and result.before[name], (left, name, result)
        before, after = result.median_ms("before", name), result.median_ms("after", name)
        assert max(after, floor) <= FACTOR * max(before, floor), \
            f"{name} with {left:,} messages left: {before:.1f} ms before a removal, {after:.1f} ms after"


def test_the_index_a_tab_reads_at_a_removal_does_not_grow_with_the_session(removal: dict[int, RemovalResult]) -> None:
    short, long = (statistics.median(removal[left].index_bytes) for left in (SHORT, LONG))
    assert max(long, REMOVAL_INDEX_FLOOR) <= FACTOR * max(short, REMOVAL_INDEX_FLOOR), \
        f"index read at a removal: {short:.0f} bytes with {SHORT:,} messages left, {long:.0f} with {LONG:,}"


def test_nine_live_tabs_look_as_often_as_one(tabs: dict[int, TabsResult]) -> None:
    """A look no longer reads the session again (9 tabs: 11 looks
    a second for each, 1 tab: 11.6; before, 4.6 and 12.0). With one request for each look
    and kept connections: 11.6 and 11.5 at 5,000 messages."""
    one, nine = tabs[1], tabs[9]
    cores = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    share = TAB_SHARE if cores >= TAB_CORES else SMALL_TAB_SHARE
    assert nine.looks_per_tab >= share * one.looks_per_tab, \
        f"looks/s of each tab: 1 tab {one.looks_per_tab:.1f}, 9 tabs {nine.looks_per_tab:.1f} ({cores} cores)"


# A file system on which each call takes this long (Windows, a busy disk after many files were
# written: a look's refresh took 10 to 100 ms in CI, the server waiting, not working).
# A look that waits now takes at most two refreshes (the one under way, then the one after it):
# 40 ms of the 80 ms between looks, room left for a slow machine (at 30 ms an Ubuntu runner fell
# just short). The look before the change could not pass: 1000 / 20 / 9 = 5.6 a second.
SLOW_REFRESH_SECONDS = 0.02
# Here a look also waits for the looks that read before its refresh may begin (the refresh runs
# alone), and the 9 tabs, the server and the writer are one process: on a Windows runner 9 tabs
# got 0.72 of 1 tab (8.4 and 11.7 looks/s). Serial looks give far less: 0.13 (1.1 and 8.3) when
# each look held the lock alone to its end, 0.31 (3.6 and 11.5) when each read again in turn.
SLOW_TAB_SHARE = 0.6


def test_nine_live_tabs_look_as_often_as_one_on_a_slow_file_system(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """Each look reads what is new under the session's lock. Before, every tab's look read it
    again, one after the other: with a refresh of 20 ms, 9 tabs could look at most 1000 / 20 / 9 =
    5.6 times a second each (3.6 measured, 1 tab 11.5), and on a Windows runner 1.1 (1 tab: 8.3). Looks that wait while
    another one reads now take what that one read when it began after they asked."""
    from sirr.report import live as live_module

    refresh = live_module.LiveSession._refresh

    def slow(self: live_module.LiveSession) -> None:
        time.sleep(SLOW_REFRESH_SECONDS)
        refresh(self)

    monkeypatch.setattr(live_module.LiveSession, "_refresh", slow)
    with Bench(tmp_path, separate_process=False) as bench:
        recording = bench.recording("slow@5009")
        try:
            recording.fill(2000)
            one, nine = (measure_tabs(bench, recording, count, TAB_SECONDS) for count in (1, 9))
        finally:
            recording.stop()
    assert one.failures == 0 and nine.failures == 0, (one.errors, nine.errors)
    assert nine.looks_per_tab >= SLOW_TAB_SHARE * one.looks_per_tab, \
        f"looks/s of each tab: 1 tab {one.looks_per_tab:.1f}, 9 tabs {nine.looks_per_tab:.1f}"


def test_a_look_of_nine_tabs_costs_the_server_what_one_costs(tabs: dict[int, TabsResult]) -> None:
    """Independent of the machine: with 9 tabs the server does not do more for each request (as the
    look that read the session again did). Waiting for a lock costs no processor time; the test
    above finds that."""
    one, nine = tabs[1], tabs[9]
    if one.cpu is None or nine.cpu is None or not one.looks or not nine.looks:
        pytest.skip("the server runs in this process")
    per_one, per_nine = (1000 * result.cpu / result.requests for result in (one, nine))
    assert max(per_nine, TAB_CPU_FLOOR_MS) <= TAB_CPU_FACTOR * max(per_one, TAB_CPU_FLOOR_MS), \
        f"server ms for each request: 1 tab {per_one:.2f}, 9 tabs {per_nine:.2f}"


def test_nine_live_tabs_have_no_failed_request(tabs: dict[int, TabsResult]) -> None:
    """One request for each look on a kept connection, and a larger
    accept queue. Before, with four requests for each look, each on a new connection, a few
    connections a second were reset."""
    nine = tabs[9]
    assert nine.failures == 0, f"9 tabs: {nine.failures} failed requests: {nine.errors}"
    assert nine.connections <= 9 + nine.failures, f"9 tabs opened {nine.connections} connections"
    assert nine.requests >= len(nine.looks)  # one request for each look (more when it came in parts)


def test_one_live_tab_gets_most_of_its_looks(tabs: dict[int, TabsResult]) -> None:
    """The bench itself, so that the tests above do not pass with a broken bench: one tab gets
    most of its 12.5 looks a second (12.0 on the development computer)."""
    one = tabs[1]
    assert one.failures == 0, one.errors
    assert one.looks_per_tab > 6, f"{one.looks_per_tab:.1f} looks/s"


def test_the_script_prints_a_part(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["--quick", "--part", "folder", "--sessions", "3", "--directory", str(tmp_path / "bench")]) == 0
    out = capsys.readouterr().out
    assert "sessions in one run folder" in out and "list(folder) ms" in out
