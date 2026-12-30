"""Offline mock OpenAI-compatible judge server and concurrent runner tests."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from agent_replay.evaluators.llm_judge import (
    JudgeError,
    JudgeRequest,
    OpenAICompatibleJudge,
)
from agent_replay.runner import compare_suite
from agent_replay.suite import load_suite
from agent_replay.trace import dump_run

from .conftest import make_event, make_run


class MockJudgeServer(ThreadingHTTPServer):
    """Thread-safe mock /chat/completions endpoint."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.requests: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self.mode = "ok"

    def record(self, payload: dict[str, Any]) -> None:
        with self.lock:
            self.requests.append(payload)


class MockJudgeHandler(BaseHTTPRequestHandler):
    """Return a deterministic verdict, or a malformed body in ``malformed`` mode."""

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        server = self.server
        assert isinstance(server, MockJudgeServer)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = {"raw": raw.decode("utf-8", "replace")}
        payload["auth"] = self.headers.get("Authorization")
        server.record(payload)

        if server.mode == "malformed":
            body = b"{}"
        else:
            verdict = {"score": 0.9, "reason": "mock judge accepted"}
            body = json.dumps({"choices": [{"message": {"content": json.dumps(verdict)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Silence request logging."""


@pytest.fixture
def mock_judge_server() -> Iterator[tuple[str, MockJudgeServer]]:
    server = MockJudgeServer(("127.0.0.1", 0), MockJudgeHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_openai_judge_success_and_headers(mock_judge_server: tuple[str, MockJudgeServer]) -> None:
    base_url, server = mock_judge_server
    judge = OpenAICompatibleJudge(base_url, "mock-model", api_key="secret", timeout=5)
    verdict = judge.judge(JudgeRequest(rubric="must mention refund", output="refund done"))
    assert verdict.score == 0.9
    assert verdict.reason == "mock judge accepted"
    assert server.requests[0]["model"] == "mock-model"
    assert server.requests[0]["auth"] == "Bearer secret"


def test_openai_judge_malformed_response(mock_judge_server: tuple[str, MockJudgeServer]) -> None:
    base_url, server = mock_judge_server
    server.mode = "malformed"
    judge = OpenAICompatibleJudge(base_url, "mock-model", timeout=5)
    with pytest.raises(JudgeError, match="malformed judge response"):
        judge.judge(JudgeRequest(rubric="x", output="y"))


def test_openai_judge_unreachable_endpoint() -> None:
    judge = OpenAICompatibleJudge("http://127.0.0.1:1", "mock-model", timeout=0.2)
    with pytest.raises(JudgeError, match="unreachable"):
        judge.judge(JudgeRequest(rubric="x", output="y"))


def test_openai_judge_is_thread_safe(mock_judge_server: tuple[str, MockJudgeServer]) -> None:
    base_url, server = mock_judge_server
    judge = OpenAICompatibleJudge(base_url, "mock-model", timeout=5)

    def call(index: int) -> float:
        return judge.judge(JudgeRequest(rubric="x", output=f"y{index}")).score

    with ThreadPoolExecutor(max_workers=8) as executor:
        scores = list(executor.map(call, range(12)))
    assert scores == [0.9] * 12
    assert len(server.requests) == 12


def test_runner_uses_mock_judge_concurrently(
    tmp_path: Path, mock_judge_server: tuple[str, MockJudgeServer]
) -> None:
    base_url, server = mock_judge_server
    for index in range(3):
        case_id = f"case-{index}"
        for variant in ("base", "cand"):
            run_id = f"{case_id}@{variant}"
            run = make_run(
                run_id,
                events=[
                    make_event(
                        run_id,
                        0,
                        "final_answer",
                        name="assistant",
                        content="refund processed for the order",
                    )
                ],
                output="refund processed for the order",
                case_id=case_id,
            )
            dump_run(run, tmp_path / f"{case_id}.{variant}.jsonl")

    suite_path = tmp_path / "suite.yaml"
    suite_path.write_text(
        f"""
version: 1
name: llm concurrency
evaluators:
  - type: llm_judge
    rubric: "must mention refund and order"
    threshold: 0.5
    provider: openai_compatible
    base_url: {base_url}
    model: mock-model
    timeout: 5
cases:
  - id: case-0
    baseline: case-0.base.jsonl
    candidate: case-0.cand.jsonl
  - id: case-1
    baseline: case-1.base.jsonl
    candidate: case-1.cand.jsonl
  - id: case-2
    baseline: case-2.base.jsonl
    candidate: case-2.cand.jsonl
""",
        encoding="utf-8",
    )
    suite = load_suite(suite_path)
    server.requests.clear()
    report = compare_suite(suite, suite_path, max_workers=4)
    assert report.worker_count == 3
    assert report.summary.total_cases == 3
    assert report.summary.candidate_pass_rate == 1.0
    assert report.summary.regressions == 0
    assert len(server.requests) == 6
    assert all(request["model"] == "mock-model" for request in server.requests)
