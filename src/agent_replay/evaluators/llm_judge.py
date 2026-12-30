"""Pluggable LLM-as-a-judge evaluator.

Two clients ship out of the box:

* :class:`MockJudge` - fully offline, deterministic keyword coverage heuristic.
  Use it in unit tests and in CI so that evaluating traces never requires network
  access or an API key.
* :class:`OpenAICompatibleJudge` - talks to any ``/chat/completions`` endpoint
  (OpenAI, Azure-compatible gateways, vLLM, Ollama, LiteLLM, ...).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Protocol
from urllib.error import URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field

from agent_replay.evaluators.base import (
    CheckResult,
    EvalResult,
    Evaluator,
    EvaluatorConfigError,
)
from agent_replay.evaluators.targets import TargetError, as_text, resolve_target
from agent_replay.models import AgentRun
from agent_replay.suite import EvaluatorSpec


class JudgeError(RuntimeError):
    """Raised when a judge cannot produce a verdict."""


class JudgeRequest(BaseModel):
    """Everything the judge needs to score one run."""

    model_config = ConfigDict(extra="forbid")

    rubric: str
    output: str
    input: str | None = None


class JudgeVerdict(BaseModel):
    """A judge's verdict: a 0..1 score plus a human-readable reason."""

    model_config = ConfigDict(extra="forbid")

    score: float = Field(ge=0.0, le=1.0)
    reason: str = ""
    raw: str | None = None


class JudgeClient(Protocol):
    """Minimal protocol for judge backends."""

    def judge(self, request: JudgeRequest) -> JudgeVerdict:
        """Score ``request.output`` against ``request.rubric``."""
        ...


_STOPWORDS = frozenset(
    {
        "must",
        "should",
        "shall",
        "the",
        "and",
        "answer",
        "answers",
        "response",
        "output",
        "mention",
        "mentions",
        "include",
        "includes",
        "contain",
        "contains",
        "exactly",
        "about",
        "with",
        "that",
        "this",
        "from",
        "into",
        "when",
        "then",
        "than",
        "have",
        "has",
        "are",
        "was",
        "were",
        "will",
        "would",
        "could",
        "also",
        "only",
        "text",
        "final",
        "user",
        "agent",
        "clear",
        "clearly",
        "concise",
        "detailed",
        "correct",
        "correctly",
        "informative",
        "relevant",
        "accurate",
        "helpful",
    }
)

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")
_QUOTED_RE = re.compile(r"[\"']([^\"']{3,})[\"']")


def extract_rubric_keywords(rubric: str) -> list[str]:
    """Extract the content words a response is expected to cover."""
    keywords: list[str] = []
    for quoted in _QUOTED_RE.findall(rubric):
        lowered = quoted.strip().lower()
        if lowered and lowered not in keywords:
            keywords.append(lowered)
    for word in _WORD_RE.findall(rubric):
        lowered = word.lower()
        if len(lowered) < 4 or lowered in _STOPWORDS or lowered in keywords:
            continue
        keywords.append(lowered)
    return keywords


class MockJudge:
    """Deterministic offline judge based on rubric keyword coverage.

    The score is the fraction of rubric keywords present in the candidate output.
    It is intentionally simple and reproducible; swap in a real judge for semantic
    grading.
    """

    def judge(self, request: JudgeRequest) -> JudgeVerdict:
        keywords = extract_rubric_keywords(request.rubric)
        output = request.output.lower()
        if not keywords:
            score = 0.5 if output.strip() else 0.0
            return JudgeVerdict(
                score=score,
                reason="rubric has no extractable keywords; scored on non-empty output",
            )
        matched = [keyword for keyword in keywords if keyword in output]
        missing = [keyword for keyword in keywords if keyword not in output]
        score = round(len(matched) / len(keywords), 4)
        if missing:
            reason = (
                f"matched {len(matched)}/{len(keywords)} rubric keywords; "
                f"missing: {', '.join(missing)}"
            )
        else:
            reason = f"matched all {len(keywords)} rubric keywords"
        return JudgeVerdict(score=score, reason=reason)


class OpenAICompatibleJudge:
    """Judge backed by an OpenAI-compatible ``/chat/completions`` endpoint."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def judge(self, request: JudgeRequest) -> JudgeVerdict:
        payload = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a strict evaluation judge. Score how well the candidate "
                        "output satisfies the rubric. Reply with JSON only: "
                        '{"score": <0..1>, "reason": "<short justification>"}'
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Rubric:\n{request.rubric}\n\nCandidate output:\n{request.output}\n"
                    ),
                },
            ],
            "response_format": {"type": "json_object"},
        }
        data = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        http_request = Request(
            f"{self.base_url}/chat/completions", data=data, headers=headers, method="POST"
        )
        try:
            with urlopen(http_request, timeout=self.timeout) as response:
                body = response.read()
        except URLError as exc:
            raise JudgeError(f"judge endpoint unreachable: {exc}") from exc
        try:
            parsed = json.loads(body)
            content = parsed["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise JudgeError(f"malformed judge response: {body[:200]!r}") from exc
        if not isinstance(content, str):
            content = json.dumps(content)
        return parse_verdict(content)


_FENCE_RE = re.compile(r"```(?:json)?\s*(?P<body>.*?)```", re.DOTALL)


def parse_verdict(content: str) -> JudgeVerdict:
    """Parse a judge response into a verdict, tolerating fences and 0-100 scales."""
    text = content.strip()
    fence = _FENCE_RE.search(text)
    if fence:
        text = fence.group("body").strip()
    try:
        payload: Any = json.loads(text)
    except json.JSONDecodeError as exc:
        raise JudgeError(f"judge did not return JSON: {content[:200]!r}") from exc
    if not isinstance(payload, dict):
        raise JudgeError(f"judge JSON must be an object, got {type(payload).__name__}")
    raw_score = payload.get("score", payload.get("rating"))
    if isinstance(raw_score, bool) or not isinstance(raw_score, (int, float)):
        raise JudgeError(f"judge response is missing a numeric 'score': {content[:200]!r}")
    score = float(raw_score)
    if score > 1.0:
        score = score / 100.0
    score = min(max(score, 0.0), 1.0)
    reason = payload.get("reason") or payload.get("explanation") or payload.get("rationale") or ""
    return JudgeVerdict(score=score, reason=str(reason), raw=content)


def build_judge_client(options: dict[str, Any]) -> JudgeClient:
    """Build a judge backend from evaluator options."""
    provider = str(options.get("provider", "mock"))
    if provider == "mock":
        return MockJudge()
    if provider in {"openai", "openai_compatible"}:
        base_url = options.get("base_url")
        model = options.get("model")
        if not isinstance(base_url, str) or not base_url:
            raise EvaluatorConfigError("llm_judge: 'base_url' is required for openai provider")
        if not isinstance(model, str) or not model:
            raise EvaluatorConfigError("llm_judge: 'model' is required for openai provider")
        api_key = options.get("api_key")
        if not isinstance(api_key, str):
            env_name = str(options.get("api_key_env", "OPENAI_API_KEY"))
            api_key = os.environ.get(env_name)
        timeout = float(options.get("timeout", 30.0))
        return OpenAICompatibleJudge(base_url, model, api_key=api_key, timeout=timeout)
    raise EvaluatorConfigError(f"llm_judge: unknown provider {provider!r}")


class LLMJudge(Evaluator):
    """Score a run value against a natural-language rubric.

    Options:
        rubric: what a good answer must contain (required)
        threshold: minimum score to pass (default ``0.6``)
        target: value to judge (default ``output``)
        provider: ``mock`` (default) or ``openai_compatible``
        base_url / model / api_key_env / timeout: OpenAI-compatible settings
    """

    type = "llm_judge"

    def __init__(self, spec: EvaluatorSpec, base_dir: Path) -> None:
        super().__init__(spec, base_dir)
        rubric = self.require_option("rubric")
        if not isinstance(rubric, str) or not rubric.strip():
            raise EvaluatorConfigError("llm_judge: 'rubric' must be a non-empty string")
        self.rubric = rubric
        self.threshold = float(self.option("threshold", 0.6))
        if not 0.0 <= self.threshold <= 1.0:
            raise EvaluatorConfigError("llm_judge: 'threshold' must be between 0 and 1")
        self.target = str(self.option("target", "output"))
        self.provider = str(self.option("provider", "mock"))
        self.client = build_judge_client(self.options)

    def evaluate(self, run: AgentRun) -> EvalResult:
        try:
            value = resolve_target(run, self.target)
        except TargetError as exc:
            return self._fail(str(exc))
        text = as_text(value)
        if not text.strip():
            return self._fail(f"target {self.target!r} is empty; nothing to judge")
        request = JudgeRequest(rubric=self.rubric, output=text, input=run.input)
        try:
            verdict = self.client.judge(request)
        except JudgeError as exc:
            return self._fail(f"judge request failed: {exc}")
        passed = verdict.score >= self.threshold
        return EvalResult.from_checks(
            self.type,
            self.evaluator_id,
            [
                CheckResult(
                    name="judge_score",
                    passed=passed,
                    message=(
                        f"judge score {verdict.score:.2f} >= threshold {self.threshold:.2f}: "
                        f"{verdict.reason}"
                        if passed
                        else f"judge score {verdict.score:.2f} < threshold "
                        f"{self.threshold:.2f}: {verdict.reason}"
                    ),
                    details={
                        "score": verdict.score,
                        "threshold": self.threshold,
                        "provider": self.provider,
                        "target": self.target,
                    },
                )
            ],
        )

    def _fail(self, message: str) -> EvalResult:
        return EvalResult.from_checks(
            self.type,
            self.evaluator_id,
            [CheckResult(name="judge_score", passed=False, message=message)],
        )
