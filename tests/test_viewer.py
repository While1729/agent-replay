"""Tests for the local trace viewer server and its bundled frontend."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agent_replay.trace import dump_run
from agent_replay.viewer import DIST_DIR, create_server, make_handler, server_url

from .conftest import make_event, make_run


@pytest.fixture
def viewer_server(tmp_path: Path):
    run = make_run(
        "viewer-run",
        events=[
            make_event(
                "viewer-run", 0, "tool_call", name="lookup", arguments={"id": 1}, call_id="c"
            ),
            make_event(
                "viewer-run", 1, "tool_result", name="lookup", call_id="c", result={"ok": True}
            ),
        ],
        output="done",
    )
    trace = dump_run(run, tmp_path / "trace.jsonl")
    server = create_server(trace, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _get(url: str) -> tuple[int, bytes]:
    with urllib.request.urlopen(url, timeout=5) as response:
        return response.status, response.read()


def test_health_and_runs_endpoints(viewer_server) -> None:
    url = server_url(viewer_server)
    status, body = _get(url + "api/health")
    assert status == 200
    assert json.loads(body) == {"status": "ok"}

    status, body = _get(url + "api/runs")
    assert status == 200
    payload = json.loads(body)
    assert payload["source"].endswith("trace.jsonl")
    assert payload["runs"][0]["run_id"] == "viewer-run"
    assert payload["runs"][0]["events"][0]["type"] == "tool_call"


def test_index_serves_bundled_viewer(viewer_server) -> None:
    status, body = _get(server_url(viewer_server))
    assert status == 200
    html = body.decode("utf-8")
    assert "AgentReplay" in html
    assert "Diff" in html
    assert "jsonl" in html.lower()


def test_bad_trace_returns_json_error(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{not json}\n", encoding="utf-8")
    server = create_server(bad, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _get(server_url(server) + "api/runs")
        assert exc_info.value.code == 400
        assert "invalid JSON" in exc_info.value.read().decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_fallback_page_when_assets_missing(tmp_path: Path) -> None:
    server = create_server(directory=tmp_path, port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        status, body = _get(server_url(server))
        assert status == 200
        assert "Viewer assets are not built" in body.decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_make_handler_binds_source(tmp_path: Path) -> None:
    handler = make_handler(DIST_DIR, tmp_path / "runs.jsonl")
    assert handler.dist_dir == DIST_DIR
    assert handler.runs_file == tmp_path / "runs.jsonl"


def test_bundled_frontend_has_file_loader_and_diff_controls() -> None:
    html = (DIST_DIR / "index.html").read_text(encoding="utf-8")
    assert 'type="file"' in html
    assert "dragover" in html or "drop" in html
    assert "baseline" in html
    assert "candidate" in html
    assert "tool" in html.lower()
    assert "diff" in html.lower()
