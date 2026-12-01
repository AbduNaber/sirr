"""The command lines SIRR shows for copying (``sirr.run.runspec.command_line``) give the same
words when they are pasted into PowerShell, the default terminal of VS Code on Windows.

On Windows ``command_line`` quotes for PowerShell: a quote inside '...' is doubled
(``'C:\\Users\\O''Brien\\alpha.ksy'``), which both PowerShells read as one word.

Each line is run in PowerShell with Python in place of ``sirr``; Python prints the words it
was given. Only on Windows, with each PowerShell that is installed (Windows PowerShell 5.1
and PowerShell 7).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys

import pytest

from sirr.run.runspec import command_line

SHELLS = [name for name in ("powershell", "pwsh") if sys.platform == "win32" and shutil.which(name)]

WORDS = [
    ["run", "meter", "--port", "5005"],
    ["run", "meter", "status", "--port", "5005,5006"],
    ["replay", r"C:\Users\me\SIRR-Data\recordings\demo@5005\20261201-090000", "--from", "#3", "--until", "#30"],
    ["protocol", "add", r"C:\my data\alpha.ksy"],
    ["protocol", "add", r"C:\Users\O'Brien\alpha.ksy"],
    ["send", "demo", "--port", "5005", "--set", "items[*].value=3"],
]


@pytest.mark.skipif(not SHELLS, reason="needs Windows with PowerShell")
@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("words", WORDS, ids=lambda words: " ".join(words[:2]) + f" ({len(words)})")
def test_a_copied_command_gives_the_same_words_in_powershell(shell: str, words: list[str]) -> None:
    line = command_line(words)
    assert line.startswith("sirr ")
    script = "import sys,json;print(json.dumps(sys.argv[1:]))"
    command = f"& '{sys.executable}' -c '{script}' {line[len('sirr '):]}"
    done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", command],
                          capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, (line, done.stderr)
    assert json.loads(done.stdout) == words, line
