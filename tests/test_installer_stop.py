"""Updating or removing the Windows user package while SIRR still runs from it.

Runs, sends and replays that VS Code starts keep running after it closes (D-22) and hold
the files of the installation folder. packaging/user/install.ps1 lists them, asks before
stopping them (default no) and stops them with the installed (old) sirr. PowerShell cannot
run here, so the script's text is checked for those steps; ``sirr status --json``, which
the script asks, is run for real.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import replace

import pytest

from conftest import PLAIN_PROTOCOL, PROJECT_ROOT, make_run
from sirr.cli import EXIT_OK, main
from sirr.protocols.library import DataFolder
from sirr.run.running import register
from sirr.send.progress import SendProgress

INSTALL_PS1 = PROJECT_ROOT / "packaging" / "user" / "install.ps1"


@pytest.fixture(scope="module")
def script() -> str:
    return INSTALL_PS1.read_text(encoding="utf-8")


def _function(script: str, name: str) -> str:
    """The text of PowerShell function ``name``, up to the next function or top-level code."""
    match = re.search(rf"^function {name}\b.*?(?=^function |^if \(|\Z)", script, re.S | re.M)
    assert match, f"no function {name} in install.ps1"
    return match.group(0)


def test_script_is_ascii(script: str) -> None:
    # Windows PowerShell 5.1 reads a script without a byte order mark in the ANSI code page.
    assert script.isascii()


def test_running_sirr_is_checked_before_files_are_replaced_or_removed(script: str) -> None:
    update = script.index('Stop-RunningSirr "updated" "install.cmd"')
    assert update < script.index("# Replace the program files")
    assert update < script.index("Remove-Item -Recurse -Force $path", update)
    uninstall = script.index("if ($Uninstall) {")
    removal = script.index('Stop-RunningSirr "removed" "install.cmd -Uninstall"')
    assert uninstall < removal < script.index("Remove-Item -Recurse -Force $path", uninstall)


def test_the_processes_holding_the_files_are_found(script: str) -> None:
    holders = _function(script, "Get-Holders")
    assert "Get-CimInstance Win32_Process" in holders and "ExecutablePath" in holders
    assert "StartsWith($prefix" in holders  # whose program is in the installation folder
    assert "Get-Process" in holders  # when CIM cannot answer


def test_the_installed_sirr_is_asked(script: str) -> None:
    assert '$InstalledSirr = Join-Path $TargetFull "bin\\sirr.exe"' in script
    assert '"python\\python.exe"' in script and '@("-m", "sirr")' in script  # without bin\sirr.exe
    status = _function(script, "Get-SirrStatus")
    assert "status --json 2>$null" in status and "ConvertFrom-Json" in status
    assert "$LASTEXITCODE -ne 0) { return $null }" in status  # 0.31 and older: no --json
    stop = _function(script, "Stop-RunningSirr")
    assert "stop --port $port --no-wait" in stop and "stop --all --no-wait" in stop
    # Files are removed only after the function returns: the old sirr is asked before.
    assert script.index("function Stop-RunningSirr") < script.index('Stop-RunningSirr "updated"')


def test_it_asks_before_stopping_and_no_is_the_default(script: str) -> None:
    stop = _function(script, "Stop-RunningSirr")
    ask = stop.index("Read-Answer")
    assert '"$question [y/N]"' in stop
    assert 'if ($answer -notmatch "^\\s*(y|yes)\\s*$")' in stop  # anything but y or yes is no
    no = stop.index("if ($answer -notmatch")
    assert ask < no < stop.index("stop --port") and no < stop.index("Stop-Process")
    no_branch = stop[no:stop.index('Write-Host "Stopping..."')]
    assert "Nothing was stopped or changed. Run $Again again and answer y, or stop them yourself first:" in no_branch
    assert "sirr status" in no_branch and "sirr stop --all" in no_branch and "exit 1" in no_branch
    assert "Stop-Process" not in no_branch and "stop --" not in no_branch.replace("sirr stop --all", "")


def test_without_a_console_the_answer_is_no(script: str) -> None:
    answer = _function(script, "Read-Answer")
    assert "[Console]::IsInputRedirected" in answer and "[Environment]::UserInteractive" in answer
    assert answer.count("return $null") == 2  # no console, and Read-Host failing (-NonInteractive)
    stop = _function(script, "Stop-RunningSirr")
    assert 'if ($null -eq $answer) { Write-Host "No one can answer here (no console), so the answer is no." }' in stop


def test_yes_stops_waits_with_a_timeout_and_says_what_is_left(script: str) -> None:
    assert "$StopWaitSeconds = 30" in script
    stop = _function(script, "Stop-RunningSirr")
    yes = stop[stop.index('Write-Host "Stopping..."'):]
    assert "Stop-Process -Id $send.Id" in yes  # a send or replay: no session to close
    assert "$deadline = (Get-Date).AddSeconds($StopWaitSeconds)" in yes
    assert "while (@(Get-Holders).Count -gt 0 -and (Get-Date) -lt $deadline)" in yes
    assert "these did not stop within $StopWaitSeconds s, so nothing was changed:" in yes
    assert yes.index("exit 1") < yes.index('Write-Host "Stopped."')


def test_vs_code_and_other_programs_are_named_and_never_stopped(script: str) -> None:
    running = _function(script, "Get-Running")
    assert "VS Code is still open (its SIRR server, process $id): close every VS Code window" in running
    assert '$words -match "--serve" -and $process.ParentName -like "Code*"' in running
    stop = _function(script, "Stop-RunningSirr")
    others = stop[stop.index("if ($others.Count -gt 0) {"):stop.index("Read-Answer")]
    assert "Nothing was stopped or changed. Close what the list says, then run $Again again." in others
    assert "exit 1" in others  # before the question: nothing is stopped while VS Code is open


def _powershell_regex(pattern: str) -> re.Pattern[str]:
    # .NET (?<name>...) is Python (?P<name>...); PowerShell's -match ignores case.
    return re.compile(pattern.replace("(?<", "(?P<"), re.I)


def _sirr_words(script: str, command_line: str) -> str:
    """Get-SirrWords of install.ps1, its regular expressions run by Python."""
    patterns = re.findall(r"'(\^[^']*)'", _function(script, "Get-SirrWords"))
    strip, module, program = (_powershell_regex(pattern) for pattern in patterns)
    rest = strip.sub("", command_line.strip(), count=1)
    for pattern in (module, program):
        match = pattern.match(rest)
        if match:
            return match.group("words") or ""
    return rest


@pytest.mark.parametrize(("command_line", "words"), [
    (r'"C:\Users\me\AppData\Local\Programs\SIRR\python\python.exe" -m sirr run meter --port 5005',
     "run meter --port 5005"),
    (r'"C:\Users\me\AppData\Local\Programs\SIRR\python\python.exe" '
     r'"C:\Users\me\AppData\Local\Programs\SIRR\bin\sirr.exe" send demo --port 5005', "send demo --port 5005"),
    (r'C:\SIRR\python\python.exe -m sirr report --serve', "report --serve"),
    (r'"C:\my sirr tools\python\python.exe" -m sirr replay x --from #1', "replay x --from #1"),
    (r'C:\SIRR\bin\sirr.exe status', "status"),
    (r'"C:\SIRR\python\python.exe" -m sirr', ""),
])
def test_the_command_lines_are_read(script: str, command_line: str, words: str) -> None:
    assert _sirr_words(script, command_line) == words


# sirr status --json ----------------------------------------------------------------------


def test_status_json_without_anything_running(prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status", "--json"]) == EXIT_OK
    assert json.loads(capsys.readouterr().out) == {"runs": [], "sends": []}


def test_status_json_lists_runs_sends_and_replays(prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    register(prepared, replace(make_run(prepared, "demo", 5005), saved=("lab.run", 1)))
    register(prepared, make_run(prepared, PLAIN_PROTOCOL, 5005))
    register(prepared, make_run(prepared, "demo", 5006), pid=2**22 + 777)  # dead: removed
    send = SendProgress(prepared.root, "sirr send demo --port 5005", pid=os.getpid())
    send.line("127.0.0.1", 5005, 0)
    assert main(["status", "--json"]) == EXIT_OK
    out, err = capsys.readouterr()
    assert "Removed the running file of demo@5006" in err
    status = json.loads(out)
    assert [(run["name"], run["port"], run["protocol"], run["pid"]) for run in status["runs"]] == [
        ("demo@5005", 5005, "demo", os.getpid()), (f"{PLAIN_PROTOCOL}@5005", 5005, PLAIN_PROTOCOL, os.getpid())]
    first = status["runs"][0]
    assert first["origin"] == "lab.run line 1" and first["rules"] == "demo.rules.ini"
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", first["since"])
    assert out.isascii()  # PowerShell reads it in the console's code page
    (state,) = status["sends"]
    assert state["pid"] == os.getpid() and state["kind"] == "send"
    assert (state["host"], state["port"], state["saved"], state["session"]) == ("127.0.0.1", 5005, None, None)
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", state["since"])
    send.finish(0)


def test_status_json_names_a_replay(prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    replay = SendProgress(prepared.root, "sirr replay x", pid=os.getpid(),
                          extra={"kind": "replay", "session": "meter@5005/20261124-145800", "first": 1, "until": 9})
    replay.line("127.0.0.1", 5005, 9)
    assert main(["status", "--json"]) == EXIT_OK
    (state,) = json.loads(capsys.readouterr().out)["sends"]
    assert (state["kind"], state["session"]) == ("replay", "meter@5005/20261124-145800")
    replay.finish(0)


def test_status_without_json_is_unchanged(prepared: DataFolder, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status"]) == EXIT_OK
    assert "Nothing listens now" in capsys.readouterr().out


def test_guide_tells_about_the_question() -> None:
    guide = (PROJECT_ROOT / "docs" / "USER-GUIDE.md").read_text(encoding="utf-8")
    assert "the installer lists them and asks" in guide


# install.cmd: a double-click waits for a key at the end ---------------------------------

INSTALL_CMD = PROJECT_ROOT / "packaging" / "user" / "install.cmd"


@pytest.fixture(scope="module")
def cmd() -> str:
    return INSTALL_CMD.read_text(encoding="utf-8")


def test_cmd_is_ascii(cmd: str) -> None:
    assert cmd.isascii()


def test_cmd_keeps_the_exit_code_of_the_installer(cmd: str) -> None:
    lines = cmd.splitlines()
    run = next(i for i, line in enumerate(lines) if line.startswith("powershell "))
    assert '-File "%~dp0install.ps1" %*' in lines[run]
    assert lines[run + 1] == 'set "SIRR_EXIT=%ERRORLEVEL%"'  # before anything can change it
    assert lines[-1] == "endlocal & endlocal & exit /b %SIRR_EXIT%"  # expanded before endlocal


def test_cmd_pauses_only_when_started_by_a_double_click(cmd: str) -> None:
    # The own path is taken while delayed expansion is off (a ! in it stays), the command
    # line with delayed expansion (quotes, spaces and & in it are not parsed).
    assert cmd.index("setlocal EnableExtensions DisableDelayedExpansion") < cmd.index('set "SIRR_SELF=%~f0"')
    assert cmd.index('set "SIRR_SELF=%~f0"') < cmd.index("setlocal EnableDelayedExpansion")
    assert 'set "SIRR_LINE=!cmdcmdline!"' in cmd
    assert 'set "SIRR_AFTER_C=!SIRR_LINE:*/c=!"' in cmd  # cmd /c: Explorer; a terminal has none
    assert 'set "SIRR_WITHOUT_SELF=!SIRR_AFTER_C:%SIRR_SELF%=!"' in cmd  # and this file's own path
    assert ('if /i not "!SIRR_AFTER_C!"=="!SIRR_LINE!" if /i not "!SIRR_WITHOUT_SELF!"=="!SIRR_AFTER_C!" '
            'set "SIRR_CLICKED=1"') in cmd
    assert "%cmdcmdline%" not in cmd and "| find" not in cmd  # a pipe would read another cmd's line
    assert cmd.count("pause") == 1
    block = cmd[cmd.index("if defined SIRR_CLICKED ("):]
    assert block.index("pause >nul") < block.index(")") < block.index("exit /b %SIRR_EXIT%")


def test_the_powershell_script_does_not_wait_itself(script: str) -> None:
    # The pause is install.cmd's, after success and failure alike: never two.
    assert "pause" not in script.lower()
    assert script.count("Read-Host") == 1  # the stop question only
    assert script.rstrip().endswith('Write-Host "The user guide is $Target\\USER-GUIDE.md."')
