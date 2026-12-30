"""Tool-argument hallucination detection.

LLM agents frequently invent argument names, enum values or filesystem paths that
do not exist in a tool's real signature.  This evaluator validates every call made
to a configured tool against a whitelist.
"""

from __future__ import annotations

import posixpath
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from agent_replay.evaluators.base import (
    CheckResult,
    EvalResult,
    Evaluator,
    EvaluatorConfigError,
)
from agent_replay.models import AgentRun, ToolCall
from agent_replay.suite import EvaluatorSpec


class ToolArgSpec(BaseModel):
    """Expected argument contract of one tool."""

    model_config = ConfigDict(extra="forbid")

    allowed_args: list[str] | None = None
    required_args: list[str] = Field(default_factory=list)
    enums: dict[str, list[Any]] = Field(default_factory=dict)
    path_roots: dict[str, str | list[str]] = Field(default_factory=dict)


class ToolArgHallucination(Evaluator):
    """Assert that tool-call arguments stay within declared contracts.

    Options::

        tools:
          lookup_order:
            allowed_args: [order_id, include_history]
            required_args: [order_id]
            enums:
              status: [paid, refunded, pending]
            path_roots:
              file_path: /data/orders
    """

    type = "tool_arg_hallucination"

    def __init__(self, spec: EvaluatorSpec, base_dir: Path) -> None:
        super().__init__(spec, base_dir)
        raw = self.require_option("tools")
        if not isinstance(raw, dict) or not raw:
            raise EvaluatorConfigError(
                "tool_arg_hallucination: 'tools' must be a non-empty mapping "
                "of tool name -> contract"
            )
        self.tools: dict[str, ToolArgSpec] = {}
        for name, config in raw.items():
            if not isinstance(config, dict):
                raise EvaluatorConfigError(
                    f"tool_arg_hallucination: contract for {name!r} must be a mapping"
                )
            try:
                self.tools[str(name)] = ToolArgSpec.model_validate(config)
            except ValidationError as exc:
                raise EvaluatorConfigError(
                    f"tool_arg_hallucination: invalid contract for {name!r}: {exc}"
                ) from exc

    def evaluate(self, run: AgentRun) -> EvalResult:
        checks: list[CheckResult] = []
        matched = [call for call in run.tool_calls if call.name in self.tools]
        for index, call in enumerate(matched):
            checks.extend(self._check_call(call, self.tools[call.name], index))
        if not matched:
            checks.append(
                CheckResult(
                    name="tool_calls",
                    passed=True,
                    message="no configured tools were called; nothing to validate",
                    details={"configured_tools": sorted(self.tools)},
                )
            )
        return EvalResult.from_checks(self.type, self.evaluator_id, checks)

    def _check_call(self, call: ToolCall, spec: ToolArgSpec, index: int) -> list[CheckResult]:
        checks: list[CheckResult] = []
        arguments = call.arguments
        label = f"{call.name}[{index}]"

        if spec.allowed_args is not None:
            unknown = sorted(set(arguments) - set(spec.allowed_args))
            checks.append(
                CheckResult(
                    name=f"allowed_args:{label}",
                    passed=not unknown,
                    message=(
                        f"{call.name!r} received unknown argument(s): {', '.join(unknown)}"
                        if unknown
                        else f"{call.name!r} arguments are all declared"
                    ),
                    details={"unknown_args": unknown, "allowed_args": spec.allowed_args},
                )
            )

        missing = [name for name in spec.required_args if name not in arguments]
        checks.append(
            CheckResult(
                name=f"required_args:{label}",
                passed=not missing,
                message=(
                    f"{call.name!r} is missing required argument(s): {', '.join(missing)}"
                    if missing
                    else f"{call.name!r} received all required arguments"
                ),
                details={"missing_args": missing},
            )
        )

        for arg, allowed in spec.enums.items():
            if arg not in arguments:
                continue
            value = arguments[arg]
            values = value if isinstance(value, list) else [value]
            invalid = [item for item in values if item not in allowed]
            checks.append(
                CheckResult(
                    name=f"enum:{label}.{arg}",
                    passed=not invalid,
                    message=(
                        f"{call.name!r}.{arg} value {invalid!r} is not an allowed enum value"
                        if invalid
                        else f"{call.name!r}.{arg} is within the declared enum"
                    ),
                    details={"value": value, "allowed": allowed},
                )
            )

        for arg, roots in spec.path_roots.items():
            if arg not in arguments:
                continue
            allowed_roots = [roots] if isinstance(roots, str) else list(roots)
            checks.append(self._check_path(call.name, arg, arguments[arg], allowed_roots, label))

        return checks

    @staticmethod
    def _check_path(tool: str, arg: str, value: Any, roots: list[str], label: str) -> CheckResult:
        values = value if isinstance(value, list) else [value]
        normalized_roots = [_normalize_path(root) for root in roots]
        violations: list[str] = []
        for item in values:
            if not isinstance(item, str):
                violations.append(f"{item!r} is not a path string")
                continue
            normalized = _normalize_path(item)
            if not any(_is_within(normalized, root) for root in normalized_roots):
                violations.append(f"{item!r} escapes allowed roots {roots}")
        passed = not violations
        return CheckResult(
            name=f"path_root:{label}.{arg}",
            passed=passed,
            message=(
                f"{tool!r}.{arg} points outside allowed roots: {'; '.join(violations)}"
                if violations
                else f"{tool!r}.{arg} stays within allowed roots"
            ),
            details={"value": value, "allowed_roots": roots},
        )


def _normalize_path(value: str) -> str:
    return posixpath.normpath(value.replace("\\", "/"))


def _is_within(path: str, root: str) -> bool:
    if path == root:
        return True
    if path.startswith("../") or path == "..":
        return False
    return path.startswith(root.rstrip("/") + "/")
