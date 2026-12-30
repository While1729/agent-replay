"""Lightweight local trace viewer.

Serves a prebuilt single-page app plus a tiny JSON API:

* ``GET /``           - the viewer UI
* ``GET /api/runs``   - the runs loaded from the file/directory given on the CLI
* ``GET /api/health`` - liveness probe
"""

from __future__ import annotations

import json
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

from agent_replay.trace import TraceFormatError, load_runs

DIST_DIR = Path(__file__).resolve().parent / "dist"

_FALLBACK_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>AgentReplay viewer</title>
<style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0b0e14;color:#e6e9f2;
font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.card{max-width:560px;padding:32px 36px;border:1px solid #232b3b;border-radius:16px;background:#121722}
h1{margin:0 0 8px;font-size:20px}code{background:#0b0e14;border:1px solid #232b3b;border-radius:6px;padding:2px 6px}
p{color:#97a1b6}pre{background:#0b0e14;border:1px solid #232b3b;border-radius:10px;padding:12px;overflow:auto}
</style></head><body><div class="card">
<h1>Viewer assets are not built</h1>
<p>The Python package is installed but the bundled frontend was not found. Build it once:</p>
<pre>cd web
npm install
npm run build</pre>
<p>Then rerun <code>agent-replay view &lt;runs.jsonl&gt;</code>.</p>
</div></body></html>
"""


class ViewerHandler(SimpleHTTPRequestHandler):
    """HTTP handler that adds the read-only runs API."""

    dist_dir: Path = DIST_DIR
    runs_file: Path | None = None
    server_version = "AgentReplayViewer/0.1"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(self.dist_dir), **kwargs)

    def do_GET(self) -> None:
        route = self.path.split("?", 1)[0]
        if route == "/api/runs":
            self._serve_runs()
            return
        if route == "/api/health":
            self._send_json(200, {"status": "ok"})
            return
        if route in ("/", "/index.html") and not (self.dist_dir / "index.html").is_file():
            self._send_bytes(200, "text/html; charset=utf-8", _FALLBACK_HTML.encode("utf-8"))
            return
        super().do_GET()

    def _serve_runs(self) -> None:
        if self.runs_file is None:
            self._send_json(200, {"runs": [], "source": None})
            return
        try:
            runs = load_runs(self.runs_file)
        except TraceFormatError as exc:
            self._send_json(400, {"error": str(exc)})
            return
        self._send_json(
            200,
            {
                "source": str(self.runs_file),
                "runs": [run.model_dump(mode="json") for run in runs],
            },
        )

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", body)

    def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Silence per-request logging; the CLI prints the URL once."""


def make_handler(directory: Path, runs_file: Path | None) -> type[ViewerHandler]:
    """Bind the viewer handler to a static directory and a runs source."""

    class BoundHandler(ViewerHandler):
        dist_dir = directory

    BoundHandler.runs_file = runs_file
    return BoundHandler


def create_server(
    runs_file: str | Path | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    directory: str | Path | None = None,
) -> ThreadingHTTPServer:
    """Create (but do not start) the viewer HTTP server."""
    static_dir = Path(directory) if directory is not None else DIST_DIR
    handler = make_handler(static_dir, Path(runs_file) if runs_file is not None else None)
    server = ThreadingHTTPServer((host, port), handler)
    return cast(ThreadingHTTPServer, server)


def server_url(server: ThreadingHTTPServer) -> str:
    """Return the browsable URL of a running server."""
    host, port = server.server_address[0], server.server_address[1]
    return f"http://{host}:{port}/"


def serve(
    runs_file: str | Path | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
) -> str:
    """Serve the viewer until interrupted and return its URL."""
    server = create_server(runs_file, host=host, port=port)
    url = server_url(server)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
        pass
    finally:
        server.server_close()
    return url


__all__ = [
    "DIST_DIR",
    "ViewerHandler",
    "create_server",
    "make_handler",
    "serve",
    "server_url",
]
