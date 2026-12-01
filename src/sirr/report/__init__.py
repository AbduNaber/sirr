"""``sirr report``: the recording viewer, served by the program on 127.0.0.1.

``open_report`` (used by ``o`` in the anomaly mode) starts a server on a
background thread for the running program; ``report_main`` serves in the
foreground until Ctrl+C.
"""

from __future__ import annotations

import threading
from pathlib import Path

from sirr.recording.index import data_files
from sirr.recording.session import SESSION_FILE, is_session_directory
from sirr.report.server import ReportServer
from sirr.viewer import open_in_browser

_servers: dict[Path, ReportServer] = {}
_servers_lock = threading.Lock()


def recording_root(folder: Path) -> Path:
    """The recording directory above ``folder``: a session, a run's folder, or itself."""
    if is_session(folder):
        return folder.parent.parent
    if any(is_session_directory(path) for path in folder.iterdir()):
        return folder.parent
    return folder


def is_session(folder: Path) -> bool:
    return (folder / SESSION_FILE).is_file() or bool(data_files(folder))


def open_report(folder: Path) -> list[str]:
    """Serve the recordings above ``folder`` (once per program) and open the viewer at it.

    Returns lines telling what happened.
    """
    folder = folder.resolve()
    root = recording_root(folder)
    with _servers_lock:
        server = _servers.get(root)
        if server is None:
            server = ReportServer(root)
            server.start()
            _servers[root] = server
    url = server.url(folder)
    browser = open_in_browser(url)
    return [f"Viewer: {url}" + (f" (opened in {browser})" if browser
                                 else " (open it in Chrome or Edge)")]


__all__ = ["ReportServer", "is_session", "open_report", "recording_root"]
