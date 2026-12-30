"""Tests for all six built-in evaluators and their shared helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from agent_replay.evaluators import (
    BudgetGuard,
    JSONSchemaMatch,
    LLMJudge,
    MockJudge,
    RegexMatch,
    ToolArgHallucination,
    ToolCallSequence,
    build_evaluators,
)
from agent_replay.evaluators.base import CheckResult, EvalResult, EvaluatorConfigError
from agent_replay.evaluators.llm_judge import (
    JudgeError,
    JudgeRequest,
    OpenAICompatibleJudge,
    build_judge_client,
    extract_rubric_keywords,
    parse_verdict,
)
from agent_replay.evaluators.targets import (
    TargetError,
    as_text,
    parse_json_value,
    resolve_target,
)
from agent_replay.suite import EvaluatorSpec

from .conftest import make_event, make_run


def build(spec: EvaluatorSpec, tmp_path: Path) -> Any:
    """Instantiate a single evaluator from a spec."""
    return build_evaluators([spec], tmp_path)[0]


# ---------------------------------------------------------------- base


def test_eval_result_from_checks() -> None:
    empty = EvalResult.from_checks("t", "id", [])
    assert empty.passed is True
    assert empty.score == 1.0
    assert empty.message == "all checks passed"

    mixed = EvalResult.from_checks(
        "t",
        "id",
        [
            CheckResult(name="a", passed=True, message="ok"),
            CheckResult(name="b", passed=False, message="bad"),
        ],
    )
    assert mixed.passed is False
    assert mixed.score == 0.5
    assert mixed.message == "bad"


def test_base_evaluator_option_helpers(tmp_path: Path) -> None:
    spec = EvaluatorSpec(type="tool_call_sequence", must_call=["x"], custom="y")
    evaluator = build(spec, tmp_path)
    assert evaluator.evaluator_id == "tool_call_sequence"
    assert evaluator.option("custom") == "y"
    assert evaluator.option("missing", "fallback") == "fallback"
    with pytest.raises(EvaluatorConfigError, match="missing required option"):
        evaluator.require_option("missing")


def test_build_evaluators_unknown_and_config_errors(tmp_path: Path) -> None:
    with pytest.raises(EvaluatorConfigError, match="unknown evaluator type"):
        build_evaluators([EvaluatorSpec(type="nope")], tmp_path)
    with pytest.raises(EvaluatorConfigError, match="budget_guard"):
        build_evaluators([EvaluatorSpec(type="budget_guard")], tmp_path)
    with pytest.raises(EvaluatorConfigError, match="must be a mapping"):
        build_evaluators([EvaluatorSpec(type="json_schema_match", schema="x")], tmp_path)


def test_build_evaluators_suffixes_duplicate_types(tmp_path: Path) -> None:
    evaluators = build_evaluators(
        [
            EvaluatorSpec(type="tool_call_sequence", must_call=["a"]),
            EvaluatorSpec(type="tool_call_sequence", must_call=["b"]),
            EvaluatorSpec(type="tool_call_sequence", id="named", must_call=["c"]),
        ],
        tmp_path,
    )
    assert [evaluator.evaluator_id for evaluator in evaluators] == [
        "tool_call_sequence#1",
        "tool_call_sequence#2",
        "named",
    ]


# ---------------------------------------------------------------- tool sequence


def test_tool_sequence_must_forbid_and_order() -> None:
    evaluator = ToolCallSequence(
        EvaluatorSpec(type="tool_call_sequence", must_call=["a"], forbid=["x"], order=["a", "b"]),
        Path("."),
    )
    run = make_run(
        events=[
            make_event("r", 0, "tool_call", name="a"),
            make_event("r", 1, "tool_call", name="b"),
        ]
    )
    result = evaluator.evaluate(run)
    assert result.passed is True
    assert len(result.checks) == 3

    bad = make_run(
        events=[
            make_event("r", 0, "tool_call", name="x"),
            make_event("r", 1, "tool_call", name="b"),
        ]
    )
    result = evaluator.evaluate(bad)
    assert result.passed is False
    assert {check.name for check in result.checks if not check.passed} == {
        "must_call:a",
        "forbid:x",
        "order:0",
    }


def test_tool_sequence_multiple_chains_and_case_insensitive() -> None:
    evaluator = ToolCallSequence(
        EvaluatorSpec(
            type="tool_call_sequence",
            must_call=["ALPHA"],
            order=[["alpha", "beta"], ["gamma", "delta"]],
            case_sensitive=False,
        ),
        Path("."),
    )
    run = make_run(
        events=[
            make_event("r", 0, "tool_call", name="Alpha"),
            make_event("r", 1, "tool_call", name="beta"),
            make_event("r", 2, "tool_call", name="gamma"),
            make_event("r", 3, "tool_call", name="delta"),
        ]
    )
    result = evaluator.evaluate(run)
    assert result.passed is True
    assert len(result.checks) == 3

    reversed_run = make_run(
        events=[
            make_event("r", 0, "tool_call", name="delta"),
            make_event("r", 1, "tool_call", name="gamma"),
            make_event("r", 2, "tool_call", name="beta"),
            make_event("r", 3, "tool_call", name="alpha"),
        ]
    )
    result = evaluator.evaluate(reversed_run)
    assert result.passed is False


@pytest.mark.parametrize(
    "options, message",
    [
        ({}, "at least one"),
        ({"must_call": "a"}, "list of strings"),
        ({"order": 42}, "list of tool names"),
        ({"order": [["a"], "b"]}, "list of tool names"),
    ],
)
def test_tool_sequence_config_errors(options: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluatorConfigError, match=message):
        ToolCallSequence(EvaluatorSpec(type="tool_call_sequence", **options), Path("."))


# ---------------------------------------------------------------- tool args


def _arg_evaluator() -> ToolArgHallucination:
    return ToolArgHallucination(
        EvaluatorSpec(
            type="tool_arg_hallucination",
            tools={
                "lookup": {
                    "allowed_args": ["order_id", "include_history", "mode", "path"],
                    "required_args": ["order_id"],
                    "enums": {"mode": ["fast", "safe"]},
                    "path_roots": {"path": "/workspace"},
                }
            },
        ),
        Path("."),
    )


def test_tool_args_accepts_valid_call() -> None:
    run = make_run(
        events=[
            make_event(
                "r",
                0,
                "tool_call",
                name="lookup",
                arguments={"order_id": "1", "mode": "fast", "path": "/workspace/a.json"},
            )
        ]
    )
    result = _arg_evaluator().evaluate(run)
    assert result.passed is True
    assert len(result.checks) == 4


def test_tool_args_detects_every_hallucination_kind() -> None:
    run = make_run(
        events=[
            make_event(
                "r",
                0,
                "tool_call",
                name="lookup",
                arguments={
                    "invented": True,
                    "mode": "turbo",
                    "path": "/etc/passwd",
                },
            )
        ]
    )
    result = _arg_evaluator().evaluate(run)
    assert result.passed is False
    names = {check.name for check in result.checks if not check.passed}
    assert names == {
        "allowed_args:lookup[0]",
        "required_args:lookup[0]",
        "enum:lookup[0].mode",
        "path_root:lookup[0].path",
    }


def test_tool_args_handles_lists_and_non_path_values() -> None:
    evaluator = ToolArgHallucination(
        EvaluatorSpec(
            type="tool_arg_hallucination",
            tools={
                "copy": {
                    "path_roots": {"paths": ["/a", "/b"]},
                    "enums": {"tags": ["x", "y"]},
                }
            },
        ),
        Path("."),
    )
    run = make_run(
        events=[
            make_event(
                "r",
                0,
                "tool_call",
                name="copy",
                arguments={"paths": ["/a/1", 5, "/c/2"], "tags": ["x", "z"]},
            )
        ]
    )
    result = evaluator.evaluate(run)
    assert result.passed is False
    assert any("not a path string" in check.message for check in result.checks)
    assert any("escapes allowed roots" in check.message for check in result.checks)
    assert any("not an allowed enum value" in check.message for check in result.checks)


def test_tool_args_no_configured_calls_is_pass() -> None:
    run = make_run(events=[make_event("r", 0, "tool_call", name="other")])
    result = _arg_evaluator().evaluate(run)
    assert result.passed is True
    assert result.checks[0].name == "tool_calls"


@pytest.mark.parametrize(
    "options, message",
    [
        ({}, "missing required option"),
        ({"tools": {}}, "non-empty mapping"),
        ({"tools": {"x": "bad"}}, "must be a mapping"),
        ({"tools": {"x": {"allowed_args": "bad"}}}, "tool_arg_hallucination"),
    ],
)
def test_tool_args_config_errors(options: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluatorConfigError, match=message):
        ToolArgHallucination(EvaluatorSpec(type="tool_arg_hallucination", **options), Path("."))


def test_path_normalization_and_boundary() -> None:
    from agent_replay.evaluators.tool_args import _is_within, _normalize_path

    assert _normalize_path("C:\\work\\a\\..\\b") == "C:/work/b"
    assert _is_within("/workspace", "/workspace") is True
    assert _is_within("/workspace/a", "/workspace") is True
    assert _is_within("../etc", "/workspace") is False
    assert _is_within("/workspace-other", "/workspace") is False


# ---------------------------------------------------------------- json schema


def test_json_schema_accepts_object_and_fenced_string() -> None:
    evaluator = JSONSchemaMatch(
        EvaluatorSpec(
            type="json_schema_match",
            schema={
                "type": "object",
                "required": ["a"],
                "properties": {"a": {"type": "integer"}},
            },
        ),
        Path("."),
    )
    assert evaluator.evaluate(make_run(output='{"a": 1}')).passed is True
    assert evaluator.evaluate(make_run(output='```json\n{"a": 2}\n```')).passed is True
    assert evaluator.evaluate(make_run(output='{"a": "not-int"}')).passed is False


def test_json_schema_reports_invalid_and_missing_targets() -> None:
    evaluator = JSONSchemaMatch(
        EvaluatorSpec(type="json_schema_match", schema={"type": "object"}),
        Path("."),
    )
    assert evaluator.evaluate(make_run(output="not json")).passed is False
    assert evaluator.evaluate(make_run(output=None)).passed is False
    assert evaluator.evaluate(make_run()).passed is False

    targeted = JSONSchemaMatch(
        EvaluatorSpec(type="json_schema_match", schema={}, target="metadata.missing"),
        Path("."),
    )
    result = targeted.evaluate(make_run())
    assert result.passed is False
    assert "not found" in result.message


def test_json_schema_config_errors() -> None:
    with pytest.raises(EvaluatorConfigError, match="missing required option"):
        JSONSchemaMatch(EvaluatorSpec(type="json_schema_match"), Path("."))
    with pytest.raises(EvaluatorConfigError, match="must be a mapping"):
        JSONSchemaMatch(EvaluatorSpec(type="json_schema_match", schema=[]), Path("."))
    with pytest.raises(EvaluatorConfigError, match="invalid JSON Schema"):
        JSONSchemaMatch(EvaluatorSpec(type="json_schema_match", schema={"type": 12}), Path("."))


# ---------------------------------------------------------------- regex


def test_regex_match_flags_and_negate() -> None:
    evaluator = RegexMatch(
        EvaluatorSpec(type="regex_match", pattern=r"order \d+", flags=["IGNORECASE"]),
        Path("."),
    )
    assert evaluator.evaluate(make_run(output="Order 5510 shipped")).passed is True
    assert evaluator.evaluate(make_run(output="nope")).passed is False

    negated = RegexMatch(
        EvaluatorSpec(type="regex_match", pattern="secret", negate=True),
        Path("."),
    )
    assert negated.evaluate(make_run(output="clean")).passed is True
    assert negated.evaluate(make_run(output="secret")).passed is False


def test_regex_reports_target_errors_and_details() -> None:
    evaluator = RegexMatch(
        EvaluatorSpec(type="regex_match", pattern="x", target="metadata.nope"),
        Path("."),
    )
    result = evaluator.evaluate(make_run())
    assert result.passed is False
    assert "not found" in result.message

    evaluator = RegexMatch(EvaluatorSpec(type="regex_match", pattern="hello"), Path("."))
    result = evaluator.evaluate(make_run(output="say hello"))
    assert result.checks[0].details["matched"] == "hello"


@pytest.mark.parametrize(
    "options, message",
    [
        ({}, "missing required option"),
        ({"pattern": ""}, "non-empty string"),
        ({"pattern": "x", "flags": "I"}, "must be a list"),
        ({"pattern": "x", "flags": ["NOPE"]}, "unknown regex flag"),
        ({"pattern": "("}, "invalid pattern"),
    ],
)
def test_regex_config_errors(options: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluatorConfigError, match=message):
        RegexMatch(EvaluatorSpec(type="regex_match", **options), Path("."))


# ---------------------------------------------------------------- budget


def test_budget_guard_passes_and_fails_each_metric() -> None:
    passing = BudgetGuard(
        EvaluatorSpec(
            type="budget_guard",
            max_latency_ms=100,
            max_cost_usd=1.0,
            max_tokens=100,
            max_tool_calls=10,
        ),
        Path("."),
    )
    run = make_run(
        events=[
            make_event(
                "r",
                0,
                "tool_call",
                name="x",
                duration_ms=10,
                usage={"prompt_tokens": 1, "completion_tokens": 1, "cost_usd": 0.1},
            )
        ]
    )
    assert passing.evaluate(run).passed is True

    failing = BudgetGuard(
        EvaluatorSpec(
            type="budget_guard",
            max_latency_ms=1,
            max_cost_usd=0.01,
            max_tokens=1,
            max_tool_calls=0,
        ),
        Path("."),
    )
    result = failing.evaluate(run)
    assert result.passed is False
    assert len(result.checks) == 4
    assert all(not check.passed for check in result.checks)


@pytest.mark.parametrize(
    "options, message",
    [
        ({}, "at least one"),
        ({"max_tokens": "1"}, "must be a number"),
        ({"max_tokens": -1}, "non-negative"),
        ({"max_tokens": True}, "must be a number"),
    ],
)
def test_budget_config_errors(options: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluatorConfigError, match=message):
        BudgetGuard(EvaluatorSpec(type="budget_guard", **options), Path("."))


# ---------------------------------------------------------------- llm judge


def test_extract_rubric_keywords_uses_quotes_and_stopwords() -> None:
    keywords = extract_rubric_keywords('Mention "refund policy" and include the order id.')
    assert "refund policy" in keywords
    assert "order" in keywords
    assert "the" not in keywords


def test_mock_judge_scores_coverage() -> None:
    judge = MockJudge()
    request = JudgeRequest(rubric="must mention refund and order", output="refund done for order")
    verdict = judge.judge(request)
    assert verdict.score == 1.0
    assert "all" in verdict.reason

    verdict = judge.judge(JudgeRequest(rubric="must mention refund and order", output="hello"))
    assert verdict.score == 0.0
    assert "missing" in verdict.reason

    verdict = judge.judge(JudgeRequest(rubric="the and of", output="hello"))
    assert verdict.score == 0.5


def test_llm_judge_mock_provider_pass_and_fail() -> None:
    evaluator = LLMJudge(
        EvaluatorSpec(type="llm_judge", rubric="must mention refund and order", threshold=0.5),
        Path("."),
    )
    assert evaluator.evaluate(make_run(output="refund for order")).passed is True
    assert evaluator.evaluate(make_run(output="nothing")).passed is False


def test_llm_judge_empty_target_and_target_error() -> None:
    evaluator = LLMJudge(EvaluatorSpec(type="llm_judge", rubric="must mention refund"), Path("."))
    assert evaluator.evaluate(make_run(output="  ")).passed is False

    targeted = LLMJudge(
        EvaluatorSpec(type="llm_judge", rubric="x", target="metadata.nope"), Path(".")
    )
    assert targeted.evaluate(make_run(output="x")).passed is False


@pytest.mark.parametrize(
    "options, message",
    [
        ({}, "missing required option"),
        ({"rubric": "  "}, "non-empty string"),
        ({"rubric": "x", "threshold": 2}, "between 0 and 1"),
        ({"rubric": "x", "provider": "nope"}, "unknown provider"),
        ({"rubric": "x", "provider": "openai"}, "base_url"),
        ({"rubric": "x", "provider": "openai", "base_url": "http://x"}, "model"),
    ],
)
def test_llm_judge_config_errors(options: dict[str, Any], message: str) -> None:
    with pytest.raises(EvaluatorConfigError, match=message):
        LLMJudge(EvaluatorSpec(type="llm_judge", **options), Path("."))


def test_build_judge_client_reads_api_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MY_KEY", "secret")
    client = build_judge_client(
        {
            "provider": "openai_compatible",
            "base_url": "http://localhost:9",
            "model": "m",
            "api_key_env": "MY_KEY",
            "timeout": 1,
        }
    )
    assert isinstance(client, OpenAICompatibleJudge)
    assert client.api_key == "secret"
    assert client.timeout == 1


def test_parse_verdict_tolerates_fences_and_percentages() -> None:
    assert parse_verdict('```json\n{"score": 0.8, "reason": "ok"}\n```').score == 0.8
    assert parse_verdict('{"score": 85}').score == 0.85
    assert parse_verdict('{"rating": 0.5}').score == 0.5


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", '{"reason": "x"}', '{"score": true}'],
)
def test_parse_verdict_rejects_bad_payloads(content: str) -> None:
    with pytest.raises(JudgeError):
        parse_verdict(content)


# ---------------------------------------------------------------- targets


def test_resolve_target_all_forms() -> None:
    run = make_run(
        input="question",
        output="answer",
        metadata={"k": "v"},
        events=[
            make_event("r", 0, "tool_call", name="tool", arguments={"a": 1}, call_id="c"),
            make_event("r", 1, "tool_result", name="tool", call_id="c", result="res"),
        ],
    )
    assert resolve_target(run, "output") == "answer"
    assert resolve_target(run, "input") == "question"
    assert resolve_target(run, "tool_args:tool") == {"a": 1}
    assert resolve_target(run, "tool_result:tool") == "res"
    assert resolve_target(run, "metadata.k") == "v"

    with pytest.raises(TargetError, match="unknown target"):
        resolve_target(run, "nope")
    with pytest.raises(TargetError, match="not found"):
        resolve_target(run, "metadata.missing")
    with pytest.raises(TargetError, match="was not called"):
        resolve_target(run, "tool_result:missing")


def test_parse_json_value_and_as_text() -> None:
    assert parse_json_value({"a": 1}) == {"a": 1}
    assert parse_json_value('```json\n{"a": 1}\n```') == {"a": 1}
    with pytest.raises(ValueError):
        parse_json_value("nope")
    assert as_text(None) == ""
    assert as_text("x") == "x"
    assert as_text({"b": 1, "a": 2}) == '{"a": 2, "b": 1}'
