"""Tests for the self-contained HTML/JSON report renderer."""

from __future__ import annotations

import json
from pathlib import Path

from agent_replay.evaluators import build_evaluators
from agent_replay.report import ReportPaths, render_html, render_json, write_report
from agent_replay.runner import (
    ComparisonReport,
    _build_summary,
    compare_runs,
)
from agent_replay.suite import EvaluatorSpec

from .conftest import make_event, make_run


def _report() -> ComparisonReport:
    baseline = make_run(
        "base",
        events=[make_event("base", 0, "tool_call", name="lookup")],
        output="base answer",
        duration_ms=100,
    )
    candidate = make_run(
        "cand",
        events=[make_event("cand", 0, "tool_call", name="lookup")],
        output="candidate answer",
        duration_ms=200,
    )
    evaluators = build_evaluators(
        [EvaluatorSpec(type="tool_call_sequence", must_call=["lookup"])], Path(".")
    )
    case = compare_runs(baseline, candidate, evaluators, case_id="case-1")
    return ComparisonReport(
        suite_name="test suite",
        suite_path="test.yaml",
        summary=_build_summary([case]),
        cases=[case],
    )


def test_render_json_is_parseable() -> None:
    payload = json.loads(render_json(_report()))
    assert payload["suite_name"] == "test suite"
    assert payload["cases"][0]["case_id"] == "case-1"
    assert payload["summary"]["total_cases"] == 1


def test_render_html_embeds_report_and_escapes_closing_tags() -> None:
    report = _report()
    report.cases[0].candidate.output = "</script><script>alert(1)</script>"  # type: ignore[union-attr]
    html = render_html(report)
    assert '<script id="report-data" type="application/json">' in html
    assert "<\\/script>" in html
    assert "</script><script>alert(1)</script>" not in html


def test_write_report_creates_both_files(tmp_path: Path) -> None:
    paths = write_report(_report(), tmp_path / "out")
    assert isinstance(paths, ReportPaths)
    assert paths.html.exists()
    assert paths.json.exists()
    assert "AgentReplay regression report" in paths.html.read_text(encoding="utf-8")
    assert json.loads(paths.json.read_text(encoding="utf-8"))["summary"]["total_cases"] == 1
