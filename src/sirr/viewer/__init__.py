"""The recording viewer: one static HTML page, and opening it.

``sirr report`` serves it (see ``sirr.report``); it loads nothing from the
internet. Its first line carries a version number. In this package it is kept
in parts (``source/``): ``viewer.html`` with a line ``<!-- include NAME -->``
for each of its stylesheet and scripts, which ``packaged_viewer`` puts back in
place, so that the page served is still one file.
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from importlib import resources
from pathlib import Path

SOURCE_FOLDER = "source"
VIEWER_FILE = "viewer.html"
_VERSION = re.compile(rb"sirr-viewer version (\d+)")
_INCLUDE = re.compile(rb"^<!-- include ([\w.-]+) -->\r?\n", re.MULTILINE)


@functools.cache
def packaged_viewer() -> bytes:
    """The whole page: the shell with its parts in place."""
    folder = resources.files(__package__).joinpath(SOURCE_FOLDER)
    shell = folder.joinpath(VIEWER_FILE).read_bytes()
    return _INCLUDE.sub(lambda match: folder.joinpath(match.group(1).decode()).read_bytes(), shell)


def viewer_version(data: bytes) -> int | None:
    match = _VERSION.search(data.split(b"\n", 1)[0])
    return int(match.group(1)) if match else None


def browser_command() -> list[str] | None:
    """The command starting Chrome, or else Edge; None if neither is found."""
    if sys.platform == "win32":
        roots = [os.environ.get(name, "") for name in
                 ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        for program in (r"Google\Chrome\Application\chrome.exe",
                        r"Microsoft\Edge\Application\msedge.exe"):
            for root in roots:
                if root and Path(root, program).is_file():
                    return [str(Path(root, program))]
        return None
    if sys.platform == "darwin":
        for application in ("Google Chrome", "Microsoft Edge"):
            if Path("/Applications", f"{application}.app").is_dir():
                return ["open", "-a", application]
        return None
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                 "microsoft-edge", "microsoft-edge-stable"):
        found = shutil.which(name)
        if found:
            return [found]
    return None


def open_in_browser(url: str) -> str:
    """Open ``url`` in Chrome or Edge, or else the default browser; returns which."""
    command = browser_command()
    if command is not None:
        try:
            subprocess.Popen([*command, url], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return Path(command[-1]).stem if command[0] != "open" else command[-1]
        except OSError:
            pass
    if webbrowser.open(url):
        return "the default browser"
    return ""
