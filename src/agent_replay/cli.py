"""AgentReplay command line interface."""

from __future__ import annotations

import webbrowser
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from agent_replay import __version__
from agent_replay.evaluators import build_evaluators
from agent_replay.evaluators.base import EvaluatorConfigError
from agent_replay.golden import GoldenSuiteError, golden_stats, load_golden_suite
from agent_replay.report import write_report
from agent_replay.runner import ComparisonReport, compare_suite
from agent_replay.suite import SuiteError, load_suite, resolve_cases
from agent_replay.trace import TraceFormatError, load_run, load_runs
from agent_replay.viewer import server as viewer_server

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Trace recording, tool-call hallucination detection and CI regression "
    "evaluation for AI agents.",
)
golden_app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Validate and inspect the golden evaluation dataset.",
)
app.add_typer(golden_app, name="golden")
console = Console()
err_console = Console(stderr=True)

EXIT_OK = 0
EXIT_REGRESSION = 1
EXIT_USAGE = 2


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"agent-replay {__version__}")
        raise typer.Exit(EXIT_OK)


@app.callback()
def _root(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """AgentReplay: regression testing for AI agents."""


@app.command()
def run(
    suite: Path = typer.Option(
        ...,
        "--suite",
        "-s",
        exists=True,
        dir_okay=False,
        readable=True,
        help="Path to the YAML suite file.",
    ),
    out: Path = typer.Option(
        Path("reports"),
        "--out",
        "-o",
        help="Directory where report.html and report.json are written.",
    ),
    max_workers: int = typer.Option(4, "--max-workers", "-j", min=1, help="Parallel case workers."),
    fail_on_regression: bool = typer.Option(
        True,
        "--fail-on-regression/--no-fail-on-regression",
        help="Exit with code 1 when a case regresses (default: on).",
    ),
    quiet: bool = typer.Option(False, "--quiet", "-q", help="Only print the report paths."),
) -> None:
    """Run a suite and compare every candidate trace against its baseline."""
    try:
        suite_config = load_suite(suite)
        report = compare_suite(suite_config, suite, max_workers=max_workers)
    except (SuiteError, EvaluatorConfigError, TraceFormatError) as exc:
        err_console.print(f"[bold red]error:[/] {exc}")
        raise typer.Exit(EXIT_USAGE) from exc

    paths = write_report(report, out)
    if not quiet:
        _print_report(report, paths.html, paths.json)
    else:
        console.print(str(paths.html))
        console.print(str(paths.json))

    if report.has_errors or (fail_on_regression and report.has_regressions):
        raise typer.Exit(EXIT_REGRESSION)


@app.command()
def validate(
    suite: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
) -> None:
    """Validate a suite, its evaluator configs and all referenced traces."""
    try:
        suite_config = load_suite(suite)
        base_dir = suite.parent
        cases = resolve_cases(suite_config, suite)
        for resolved in cases:
            build_evaluators([*suite_config.evaluators, *resolved.case.evaluators], base_dir)
            load_run(resolved.baseline_path)
            load_run(resolved.candidate_path)
    except (SuiteError, EvaluatorConfigError, TraceFormatError) as exc:
        err_console.print(f"[bold red]error:[/] {exc}")
        raise typer.Exit(EXIT_USAGE) from exc

    table = Table(title=f"Suite is valid: {suite_config.name}", show_lines=False)
    table.add_column("Case", style="bold")
    table.add_column("Baseline", overflow="fold")
    table.add_column("Candidate", overflow="fold")
    table.add_column("Evaluators", justify="right")
    for resolved in cases:
        table.add_row(
            resolved.case.id,
            resolved.baseline_path.name,
            resolved.candidate_path.name,
            str(len(suite_config.evaluators) + len(resolved.case.evaluators)),
        )
    console.print(table)


@golden_app.command("validate")
def golden_validate(
    path: Path = typer.Argument(
        ...,
        exists=True,
        dir_okay=False,
        readable=True,
        help="Path to golden_eval_suite.jsonl.",
    ),
) -> None:
    """Validate a golden dataset and print its distribution."""
    try:
        cases = load_golden_suite(path)
    except GoldenSuiteError as exc:
        err_console.print(f"[bold red]error:[/] {exc}")
        raise typer.Exit(EXIT_USAGE) from exc

    stats = golden_stats(cases)
    console.print()
    console.rule(f"[bold]Golden suite: {path.name}[/]")
    summary = Table(show_header=False, box=None, pad_edge=False)
    summary.add_column("metric")
    summary.add_column("value", justify="right")
    summary.add_row("cases", str(stats.total_cases))
    summary.add_row("checks", str(stats.total_checks))
    summary.add_row(
        "pass threshold", f"{stats.min_pass_threshold:.2f} - {stats.max_pass_threshold:.2f}"
    )
    console.print(summary)

    modes = Table(title="Failure modes", show_lines=False)
    modes.add_column("mode", style="bold")
    modes.add_column("cases", justify="right")
    for mode, count in stats.failure_modes.items():
        modes.add_row(mode, str(count))
    console.print(modes)

    levels = Table(title="Difficulty", show_lines=False)
    levels.add_column("level", style="bold")
    levels.add_column("cases", justify="right")
    for level, count in stats.difficulties.items():
        levels.add_row(level, str(count))
    console.print(levels)


@app.command()
def view(
    path: Path | None = typer.Argument(
        None,
        exists=True,
        readable=True,
        help=(
            "Trace .jsonl file or directory to inspect. "
            "Optional: you can also drop a file into the UI."
        ),
    ),
    port: int = typer.Option(
        8765, "--port", "-p", min=0, max=65535, help="HTTP port (0 = random)."
    ),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind address."),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open a browser tab."),
) -> None:
    """Serve the local trace viewer (timeline waterfall + argument diff)."""
    if path is not None:
        try:
            runs = load_runs(path)
        except TraceFormatError as exc:
            err_console.print(f"[bold red]error:[/] {exc}")
            raise typer.Exit(EXIT_USAGE) from exc
        console.print(f"Loaded [bold]{len(runs)}[/] run(s) from {path}")

    server = viewer_server.create_server(path, host=host, port=port)
    url = viewer_server.server_url(server)
    console.print(f"AgentReplay viewer running at [bold cyan]{url}[/]")
    console.print("Press Ctrl+C to stop.")
    if not no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:  # pragma: no cover - interactive Ctrl+C
        console.print("\nStopped.")
    finally:
        server.server_close()


def _print_report(report: ComparisonReport, html_path: Path, json_path: Path) -> None:
    summary = report.summary
    console.print()
    console.rule(f"[bold]AgentReplay - {report.suite_name}[/]")
    table = Table(show_header=False, box=None, pad_edge=False)
    table.add_column("metric")
    table.add_column("value", justify="right")
    table.add_row("cases", str(summary.total_cases))
    table.add_row("candidate pass rate", f"{summary.candidate_pass_rate:.1%}")
    table.add_row("baseline pass rate", f"{summary.baseline_pass_rate:.1%}")
    regression_value = f"[bold red]{summary.regressions}[/]" if summary.regressions else "0"
    table.add_row("regressions", regression_value)
    table.add_row(
        "improvements", f"[bold green]{summary.improvements}[/]" if summary.improvements else "0"
    )
    table.add_row("errors", str(summary.errors))
    if summary.avg_latency_delta_ms is not None:
        table.add_row("avg latency delta", f"{summary.avg_latency_delta_ms:+.1f} ms")
    if summary.avg_cost_delta_usd is not None:
        table.add_row("avg cost delta", f"{summary.avg_cost_delta_usd:+.5f} USD")
    console.print(table)

    regressions = [case for case in report.cases if case.status.value == "regression"]
    if regressions:
        detail = Table(title="Regressed cases", title_style="bold red")
        detail.add_column("case", style="bold")
        detail.add_column("regressed evaluators")
        detail.add_column("candidate", justify="right")
        for case in regressions:
            score = f"{(case.candidate.score * 100) if case.candidate else 0:.0f}%"
            detail.add_row(case.case_id, ", ".join(case.regressed_evaluators) or "-", score)
        console.print(detail)

    errors = [case for case in report.cases if case.status.value == "error"]
    if errors:
        detail = Table(title="Errors", title_style="bold red")
        detail.add_column("case", style="bold")
        detail.add_column("error")
        for case in errors:
            detail.add_row(case.case_id, case.error or "unknown error")
        console.print(detail)

    console.print(f"\nHTML report: [bold]{html_path}[/]")
    console.print(f"JSON report: {json_path}\n")


def main() -> None:
    """Console script entry point."""
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
