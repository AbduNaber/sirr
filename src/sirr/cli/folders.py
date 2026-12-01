"""``sirr open``: a folder of the data folder in the file manager.

SIRR writes only into its data folder (docs/DECISIONS.md, D-19); this is how a
user finds an export or a recording without knowing the path.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from sirr.cli.common import EXIT_OK, EXIT_STARTUP_ERROR, PROG_NAME, data_folder

FOLDERS = ("exports", "recordings", "protocols")


def open_folder(path: Path) -> str | None:
    """Show ``path`` in the file manager; returns its name, or None without a desktop.

    Explorer on Windows, Finder on macOS, the desktop's file manager through
    ``xdg-open`` on Linux (only with a display and the tool).
    """
    try:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]  # noqa: S606 - a folder, not a program
            return "Explorer"
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path)], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "Finder"
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return None
        tool = shutil.which("xdg-open")
        if tool is None:
            return None
        subprocess.Popen([tool, str(path)], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return "the file manager"
    except OSError:
        return None


def open_main(argv: Sequence[str]) -> int:
    """``sirr open exports|recordings|protocols``."""
    parser = argparse.ArgumentParser(
        prog=f"{PROG_NAME} open",
        description="Open a folder of the data folder in the file manager (Explorer, Finder or "
        "the desktop's). Without a desktop, the path is printed. The folder is created when "
        "it does not exist yet.",
    )
    parser.add_argument("folder", choices=FOLDERS, metavar="FOLDER",
                        help=f"one of: {', '.join(FOLDERS)}")
    args = parser.parse_args(argv)
    data = data_folder()
    path: Path = getattr(data, args.folder)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"{PROG_NAME}: cannot create {path}: {exc}", file=sys.stderr)
        return EXIT_STARTUP_ERROR
    opened = open_folder(path)
    if opened is None:
        print(f"{args.folder}: {path}")
    else:
        print(f"{args.folder}: {path} (opened in {opened})")
    return EXIT_OK
