"""Evaluator registry and factory."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from agent_replay.evaluators.base import (
    CheckResult,
    EvalResult,
    Evaluator,
    EvaluatorConfigError,
)
from agent_replay.evaluators.budget import BudgetGuard
from agent_replay.evaluators.llm_judge import LLMJudge, MockJudge, OpenAICompatibleJudge
from agent_replay.evaluators.match import JSONSchemaMatch, RegexMatch
from agent_replay.evaluators.tool_args import ToolArgHallucination
from agent_replay.evaluators.tool_sequence import ToolCallSequence
from agent_replay.suite import EvaluatorSpec

EVALUATOR_TYPES: dict[str, type[Evaluator]] = {
    evaluator.type: evaluator
    for evaluator in (
        ToolCallSequence,
        ToolArgHallucination,
        JSONSchemaMatch,
        RegexMatch,
        BudgetGuard,
        LLMJudge,
    )
}


def build_evaluators(specs: list[EvaluatorSpec], base_dir: Path) -> list[Evaluator]:
    """Instantiate evaluators from their YAML declarations.

    When the same evaluator type appears more than once without an explicit ``id``,
    ids are suffixed (``budget_guard#1``, ``budget_guard#2``) so results stay unique.
    """
    totals = Counter(spec.type for spec in specs)
    seen: Counter[str] = Counter()
    evaluators: list[Evaluator] = []
    for spec in specs:
        evaluator_cls = EVALUATOR_TYPES.get(spec.type)
        if evaluator_cls is None:
            available = ", ".join(sorted(EVALUATOR_TYPES))
            raise EvaluatorConfigError(
                f"unknown evaluator type {spec.type!r}; available: {available}"
            )
        seen[spec.type] += 1
        instance_spec = spec
        if spec.id is None and totals[spec.type] > 1:
            instance_spec = spec.model_copy(update={"id": f"{spec.type}#{seen[spec.type]}"})
        try:
            evaluators.append(evaluator_cls(instance_spec, base_dir))
        except EvaluatorConfigError:
            raise
        except (ValueError, TypeError, KeyError) as exc:
            raise EvaluatorConfigError(f"{spec.type}: {exc}") from exc
    return evaluators


__all__ = [
    "EVALUATOR_TYPES",
    "BudgetGuard",
    "CheckResult",
    "EvalResult",
    "Evaluator",
    "EvaluatorConfigError",
    "JSONSchemaMatch",
    "LLMJudge",
    "MockJudge",
    "OpenAICompatibleJudge",
    "RegexMatch",
    "ToolArgHallucination",
    "ToolCallSequence",
    "build_evaluators",
]
