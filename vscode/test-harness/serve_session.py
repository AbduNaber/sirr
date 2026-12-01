"""The session tab outside VS Code: serves vscode/ and passes /api/* on to a
`sirr report` server of a recordings folder, so that test-harness/session.html can play the
extension's part with plain fetch().

    python vscode/test-harness/serve_session.py RECORDINGS_FOLDER [PORT]

then open http://127.0.0.1:8776/test-harness/session.html (?theme=dark, ?path=meter@5005/...).
Development only: not packaged in the .vsix."""
from __future__ import annotations

import sys
import urllib.error
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VSCODE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(VSCODE.parent / "src"))

from sirr.report import ReportServer  # noqa: E402


def main() -> None:
    report = ReportServer(Path(sys.argv[1]))
    report.start()
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8776

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def do_GET(self) -> None:  # noqa: N802
            if not self.path.startswith("/api/"):
                return super().do_GET()
            joiner = "&" if "?" in self.path else "?"
            url = f"http://127.0.0.1:{report.port}{self.path}{joiner}token={report.token}"
            try:
                with urllib.request.urlopen(url, timeout=60) as answer:
                    status, kind, body = answer.status, answer.headers["Content-Type"], answer.read()
            except urllib.error.HTTPError as error:
                status, kind, body = error.code, "text/plain", error.read()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(VSCODE)))
    print(f"http://127.0.0.1:{port}/test-harness/session.html", flush=True)
    try:
        server.serve_forever()
    finally:
        report.stop()


if __name__ == "__main__":
    main()
