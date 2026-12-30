"""CLI integration tests using Typer's test runner."""

from __future__ import annotations

from http.server import ThreadingHTTPServer
from pathlib import Path

from typer.testing import CliRunner

from agent_replay.cli import app
from agent_replay.trace import dump_run

from .conftest import SAMPLE_SUITE, make_event, make_run

runner = CliRunner()


def _write_regression_suite(tmp_path: Path) -> Path:
    baseline = make_run(
        "base",
        events=[make_event("base", 0, "final_answer", name="assistant", content="good")],
        output="good",
    )
    candidate = make_run(
        "cand",
        events=[make_event("cand", 0, "final_answer", name="assistant", content="bad")],
        output="bad",
    )
    dump_run(baseline, tmp_path / "base.jsonl")
    dump_run(candidate, tmp_path / "cand.jsonl")
    suite = tmp_path / "suite.yaml"
    suite.write_text(
        """
version: 1
name: regression demo
evaluators:
  - type: regex_match
    pattern: good
cases:
  - id: case
    baseline: base.jsonl
    candidate: cand.jsonl
""",
        encoding="utf-8",
    )
    return suite


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "agent-replay 0.1.0" in result.stdout


def test_validate_sample_suite(sample_suite_path: Path) -> None:
    result = runner.invoke(app, ["validate", str(sample_suite_path)])
    assert result.exit_code == 0
    assert "Suite is valid" in result.stdout
    assert "json-summary" in result.stdout


def test_validate_invalid_suite(tmp_path: Path) -> None:
    suite = tmp_path / "bad.yaml"
    suite.write_text("version: 1\ncases: []\n", encoding="utf-8")
    result = runner.invoke(app, ["validate", str(suite)])
    assert result.exit_code == 2
    assert "error:" in result.stderr


def test_run_writes_reports(tmp_path: Path, sample_suite_path: Path) -> None:
    out = tmp_path / "reports"
    result = runner.invoke(app, ["run", "--suite", str(sample_suite_path), "--out", str(out)])
    assert result.exit_code == 0, result.stdout
    assert (out / "report.html").exists()
    assert (out / "report.json").exists()
    assert "HTML report" in result.stdout
    assert "candidate pass rate" in result.stdout


def test_run_quiet_prints_only_paths(tmp_path: Path, sample_suite_path: Path) -> None:
    out = tmp_path / "quiet"
    result = runner.invoke(
        app, ["run", "--suite", str(sample_suite_path), "--out", str(out), "--quiet"]
    )
    assert result.exit_code == 0
    compact = result.stdout.replace("\n", "")
    assert compact == str(out / "report.html") + str(out / "report.json")


def test_run_regression_exit_codes(tmp_path: Path) -> None:
    suite = _write_regression_suite(tmp_path)
    out = tmp_path / "reports"
    result = runner.invoke(app, ["run", "--suite", str(suite), "--out", str(out)])
    assert result.exit_code == 1
    assert "Regressed cases" in result.stdout

    result = runner.invoke(
        app,
        ["run", "--suite", str(suite), "--out", str(out), "--no-fail-on-regression"],
    )
    assert result.exit_code == 0


def test_run_configuration_error(tmp_path: Path) -> None:
    dump_run(
        make_run(
            "run",
            events=[make_event("run", 0, "final_answer", name="assistant", content="ok")],
        ),
        tmp_path / "x.jsonl",
    )
    suite = tmp_path / "suite.yaml"
    suite.write_text(
        """
version: 1
evaluators:
  - type: does_not_exist
cases:
  - id: x
    baseline: x.jsonl
    candidate: x.jsonl
""",
        encoding="utf-8",
    )
    result = runner.invoke(app, ["run", "--suite", str(suite)])
    assert result.exit_code == 2
    assert "unknown evaluator type" in result.stderr


def test_golden_validate() -> None:
    result = runner.invoke(
        app, ["golden", "validate", str(SAMPLE_SUITE.parent / "golden_eval_suite.jsonl")]
    )
    assert result.exit_code == 0
    assert "Golden suite" in result.stdout
    assert "ordering_violation" in result.stdout


def test_golden_validate_bad_file(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{bad}\n", encoding="utf-8")
    result = runner.invoke(app, ["golden", "validate", str(bad)])
    assert result.exit_code == 2
    assert "invalid JSON" in result.stderr


def test_view_command_starts_server(tmp_path: Path, monkeypatch, sample_suite_path: Path) -> None:
    monkeypatch.setattr(ThreadingHTTPServer, "serve_forever", lambda self: None)
    trace_dir = sample_suite_path.parent / "traces"
    result = runner.invoke(app, ["view", str(trace_dir), "--port", "0", "--no-open"])
    assert result.exit_code == 0, result.stdout
    assert "viewer running" in result.stdout
    assert "Loaded" in result.stdout
