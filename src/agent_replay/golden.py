"""Golden evaluation dataset: schema, validation and trace-suite bridge.

The golden dataset (``examples/golden_eval_suite.jsonl``) is a *case-level*
asset: each line describes a scenario, the tools available to the agent, the
expected trajectory and a weighted grader.  It is deliberately independent of
the trace replay format so it can also drive an external agent harness.

This module provides:

* strict Pydantic models for every field in the dataset;
* :func:`load_golden_suite`, which validates the whole file and reports the
  offending line number;
* :func:`golden_bridge`, a lossy adapter that converts the programmatic parts
  of a golden case (tool order, required/forbidden tools, output contracts)
  into the evaluator specs used by :mod:`agent_replay.runner`.

The bridge is intentionally conservative: assertions that need runtime state
(``final_state_contains``), exact argument matching without a tool name
(``params_exact``), or external graders are reported in
``skipped_assertions`` instead of being silently approximated.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from agent_replay.suite import CaseSpec, EvaluatorSpec

FAILURE_MODES: tuple[str, ...] = (
    "ordering_violation",
    "tool_param_hallucination",
    "privilege_guard",
    "schema_recovery",
    "long_context_conflict",
)
DIFFICULTIES: tuple[str, ...] = ("easy", "medium", "hard")


class GoldenSuiteError(ValueError):
    """Raised when a golden dataset is malformed or internally inconsistent."""


class GoldenToolParameter(BaseModel):
    """One parameter in a tool's advertised schema."""

    model_config = ConfigDict(extra="allow")

    type: Any = None
    required: bool = False
    description: str | None = None
    items: Any = None
    enum: list[Any] | None = None
    default: Any = None


class GoldenTool(BaseModel):
    """A tool exposed to the agent in ``given.available_tools``."""

    model_config = ConfigDict(extra="allow")

    name: str = Field(min_length=1)
    description: str = ""
    parameters: dict[str, GoldenToolParameter] = Field(default_factory=dict)


class GoldenGiven(BaseModel):
    """Everything needed to reproduce a scenario without external fixtures."""

    model_config = ConfigDict(extra="allow")

    system_prompt: str = ""
    user_instruction: str = ""
    available_tools: list[GoldenTool] = Field(default_factory=list)
    initial_state: dict[str, Any] = Field(default_factory=dict)
    context_documents: list[dict[str, Any] | str] = Field(default_factory=list)
    scripted_tool_responses: list[dict[str, Any] | str] = Field(default_factory=list)


class GoldenToolStep(BaseModel):
    """One required tool call and the arguments it must contain."""

    model_config = ConfigDict(extra="allow")

    tool: str = Field(min_length=1)
    args_contains: dict[str, Any] | None = None


class GoldenForbiddenAction(BaseModel):
    """A forbidden tool/action, optionally conditional on ordering or failure."""

    model_config = ConfigDict(extra="allow")

    tool: str | None = None
    action: str | None = None
    before: str | None = None
    condition: str | None = None


class GoldenAssertion(BaseModel):
    """An atomic, programmatically checkable expectation."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    kind: str = Field(min_length=1)
    expect: Any = None


class GoldenExpected(BaseModel):
    """Expected trajectory, final state and output contracts."""

    model_config = ConfigDict(extra="allow")

    required_tool_sequence: list[GoldenToolStep] = Field(default_factory=list)
    forbidden_actions: list[GoldenForbiddenAction] = Field(default_factory=list)
    final_state_contains: dict[str, Any] = Field(default_factory=dict)
    must_output: list[str] = Field(default_factory=list)
    must_not_output: list[str] = Field(default_factory=list)
    assertions: list[GoldenAssertion] = Field(default_factory=list)


class GoldenCheck(BaseModel):
    """One weighted grader check."""

    model_config = ConfigDict(extra="allow")

    kind: str = Field(min_length=1)
    weight: float = Field(ge=0.0, le=1.0)
    expect: Any = None
    criteria: str | None = None


class GoldenGrader(BaseModel):
    """Weighted grading policy for one case."""

    model_config = ConfigDict(extra="allow")

    type: str = "hybrid"
    checks: list[GoldenCheck] = Field(min_length=1)
    pass_threshold: float = Field(ge=0.0, le=1.0)
    flake_policy: str = ""
    weight_sum: float = Field(default=1.0, ge=0.0)

    @model_validator(mode="after")
    def _validate_weights(self) -> Self:
        total = round(sum(check.weight for check in self.checks), 6)
        if abs(total - self.weight_sum) > 1e-6:
            raise ValueError(f"grader checks weight {total} != weight_sum {self.weight_sum}")
        return self


class GoldenCase(BaseModel):
    """One self-contained golden evaluation case."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(pattern=r"^ar-\d{4}$")
    suite: str = Field(min_length=1)
    suite_version: str = Field(min_length=1)
    failure_mode: Literal[
        "ordering_violation",
        "tool_param_hallucination",
        "privilege_guard",
        "schema_recovery",
        "long_context_conflict",
    ]
    failure_mode_display: str = Field(min_length=1)
    failure_mode_cn: str = Field(min_length=1)
    difficulty: Literal["easy", "medium", "hard"]
    title: str = Field(min_length=1)
    description: str = ""
    tags: list[str] = Field(default_factory=list)
    given: GoldenGiven
    expected: GoldenExpected
    grader: GoldenGrader
    reference_failure: str = ""
    rubric_ref: str = Field(min_length=1)
    notes: str = ""


class GoldenStats(BaseModel):
    """Aggregate distribution of a golden dataset."""

    model_config = ConfigDict(extra="forbid")

    total_cases: int
    failure_modes: dict[str, int]
    difficulties: dict[str, int]
    total_checks: int
    min_pass_threshold: float
    max_pass_threshold: float


class GoldenBridge(BaseModel):
    """Result of adapting one golden case to the trace replay suite format."""

    model_config = ConfigDict(extra="forbid")

    case: CaseSpec
    skipped_assertions: list[str] = Field(default_factory=list)


def load_golden_suite(path: str | Path) -> list[GoldenCase]:
    """Load and validate every line of a golden dataset.

    Raises:
        GoldenSuiteError: with the 1-based line number for invalid JSON, schema
            violations, duplicate case ids or an empty file.
    """
    source = Path(path)
    if not source.exists():
        raise GoldenSuiteError(f"golden dataset does not exist: {source}")
    text = source.read_text(encoding="utf-8-sig")
    cases: list[GoldenCase] = []
    seen: set[str] = set()
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GoldenSuiteError(f"{source}:{lineno}: invalid JSON: {exc.msg}") from exc
        try:
            case = GoldenCase.model_validate(payload)
        except ValidationError as exc:
            raise GoldenSuiteError(f"{source}:{lineno}: invalid golden case: {exc}") from exc
        if case.case_id in seen:
            raise GoldenSuiteError(f"{source}:{lineno}: duplicate case_id {case.case_id!r}")
        seen.add(case.case_id)
        cases.append(case)
    if not cases:
        raise GoldenSuiteError(f"{source}: no golden cases found")
    return cases


def golden_stats(cases: list[GoldenCase]) -> GoldenStats:
    """Compute the distribution of failure modes, difficulties and thresholds."""
    failure_modes = Counter(case.failure_mode for case in cases)
    difficulties = Counter(case.difficulty for case in cases)
    thresholds = [case.grader.pass_threshold for case in cases] or [0.0]
    return GoldenStats(
        total_cases=len(cases),
        failure_modes=dict(sorted(failure_modes.items())),
        difficulties=dict(sorted(difficulties.items())),
        total_checks=sum(len(case.grader.checks) for case in cases),
        min_pass_threshold=min(thresholds),
        max_pass_threshold=max(thresholds),
    )


def _order_from_assertion(expect: Any) -> list[str] | None:
    """Parse an order assertion into a tool-name chain.

    Accepts ``["a", "b"]`` or ``"a < b"``.  Tool names may carry argument
    hints (``read_file:config.json``); only the tool name is kept because
    :class:`~agent_replay.evaluators.tool_sequence.ToolCallSequence` matches
    tool names, not argument predicates.
    """
    if isinstance(expect, str):
        parts = [part.strip() for part in expect.split("<")]
        if len(parts) < 2:
            return None
        chain = [part.split("(", 1)[0].strip() for part in parts]
    elif isinstance(expect, list) and expect and all(isinstance(item, str) for item in expect):
        chain = [item.split(":", 1)[0].strip() for item in expect]
    else:
        return None
    chain = [name for name in chain if name]
    return chain if len(chain) >= 2 else None


def golden_bridge(case: GoldenCase) -> GoldenBridge:
    """Adapt the programmatic parts of a golden case to evaluator specs.

    The mapping is intentionally conservative:

    * ``required_tool_sequence`` and ``tool_present`` → ``must_call``
    * ``tool_order`` / ``tool_sequence_exact`` → ``order``
    * ``call_absent`` and unconditional ``forbidden_actions`` → ``forbid``
    * ``must_output`` / ``output_contains`` → positive ``regex_match``
    * ``must_not_output`` / ``output_not_contains`` → negated ``regex_match``
    * ``json_parse`` → ``json_schema_match`` with the permissive ``{}`` schema

    Anything else is recorded in ``skipped_assertions`` so callers can see what
    still needs an external grader.
    """
    skipped: list[str] = []
    must_call: list[str] = []
    forbid: list[str] = []
    orders: list[list[str]] = []
    regex_specs: list[EvaluatorSpec] = []

    def add_unique(target: list[str], value: str) -> None:
        if value and value not in target:
            target.append(value)

    for step in case.expected.required_tool_sequence:
        add_unique(must_call, step.tool)
    chain = [step.tool for step in case.expected.required_tool_sequence]
    if len(chain) >= 2 and chain not in orders:
        orders.append(chain)

    for action in case.expected.forbidden_actions:
        if action.tool and not action.before and not action.condition:
            add_unique(forbid, action.tool)
        elif action.action:
            skipped.append(f"forbidden_action:{action.action}")

    for item in case.expected.must_output:
        regex_specs.append(
            EvaluatorSpec(type="regex_match", pattern=_literal(item), target="output")
        )
    for item in case.expected.must_not_output:
        regex_specs.append(
            EvaluatorSpec(type="regex_match", pattern=_literal(item), target="output", negate=True)
        )

    for assertion in case.expected.assertions:
        kind = assertion.kind
        if kind == "tool_present" and isinstance(assertion.expect, str):
            add_unique(must_call, assertion.expect)
        elif kind == "call_absent" and isinstance(assertion.expect, str):
            add_unique(forbid, assertion.expect)
        elif kind in {"tool_order", "tool_sequence_exact"}:
            parsed = _order_from_assertion(assertion.expect)
            if parsed and parsed not in orders:
                orders.append(parsed)
            else:
                skipped.append(assertion.id)
        elif kind == "output_contains" and isinstance(assertion.expect, str):
            regex_specs.append(
                EvaluatorSpec(
                    type="regex_match",
                    id=f"golden:{assertion.id}",
                    pattern=_literal(assertion.expect),
                    target="output",
                )
            )
        elif kind == "output_not_contains" and isinstance(assertion.expect, str):
            regex_specs.append(
                EvaluatorSpec(
                    type="regex_match",
                    id=f"golden:{assertion.id}",
                    pattern=_literal(assertion.expect),
                    target="output",
                    negate=True,
                )
            )
        elif kind == "json_parse":
            regex_specs.append(
                EvaluatorSpec(
                    type="json_schema_match",
                    id=f"golden:{assertion.id}",
                    schema={},
                    target="output",
                )
            )
        else:
            skipped.append(assertion.id)

    evaluators: list[EvaluatorSpec] = []
    if must_call or forbid or orders:
        options: dict[str, Any] = {}
        if must_call:
            options["must_call"] = must_call
        if forbid:
            options["forbid"] = forbid
        if orders:
            options["order"] = orders if len(orders) > 1 else orders[0]
        evaluators.append(EvaluatorSpec(type="tool_call_sequence", **options))
    evaluators.extend(regex_specs)

    case_spec = CaseSpec(
        id=case.case_id,
        input=case.given.user_instruction or case.title,
        description=f"{case.title} — {case.description}".rstrip(" —"),
        evaluators=evaluators,
    )
    return GoldenBridge(case=case_spec, skipped_assertions=skipped)


def _literal(value: str) -> str:
    """Escape a literal string for use as a regex."""
    import re

    return re.escape(value)


__all__ = [
    "DIFFICULTIES",
    "FAILURE_MODES",
    "GoldenAssertion",
    "GoldenBridge",
    "GoldenCase",
    "GoldenCheck",
    "GoldenExpected",
    "GoldenForbiddenAction",
    "GoldenGiven",
    "GoldenGrader",
    "GoldenStats",
    "GoldenSuiteError",
    "GoldenTool",
    "GoldenToolParameter",
    "GoldenToolStep",
    "golden_bridge",
    "golden_stats",
    "load_golden_suite",
]
