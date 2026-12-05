"""Simulator CLI: inspect, dump, generate."""

from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from typing import TextIO

from common.activity_signal.models import ActivitySignal

from .dump import dump_corpus
from .generate import generate_corpus
from .inspect import render_histogram, render_report
from .org.builder import BuildOptions, build_org
from .org.model import Org
from .publish import PublishError, histogram, run_publish, validate_corpus
from .scenario.loader import ScenarioError, load_scenario
from .scenario.schema import Scenario


def emit(text: str = "", stream: TextIO | None = None) -> None:
    target = stream if stream is not None else sys.stdout
    target.write(text + "\n")
    target.flush()


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected an ISO date, got {value!r}") from exc


def _build_options(args: argparse.Namespace) -> BuildOptions:
    return BuildOptions(
        seed=getattr(args, "seed", None),
        scale=getattr(args, "scale", None),
        months=getattr(args, "months", None),
        start=getattr(args, "start", None),
        end=getattr(args, "end", None),
    )


def _generate_with_progress(
    scenario: Scenario, org: Org, args: argparse.Namespace
) -> list[ActivitySignal]:
    months = (org.window_end.year - org.window_start.year) * 12 + (
        org.window_end.month - org.window_start.month
    )
    emit(
        f"Generating corpus for scenario '{scenario.scenario.id}' "
        f"(seed {org.seed}, {months} months)..."
    )
    started = time.monotonic()
    corpus = generate_corpus(scenario, org, _selected_arcs(args), args.no_arcs)
    emit(f"Generated {len(corpus)} signals in {time.monotonic() - started:.1f}s")
    return corpus


def _run_inspect(args: argparse.Namespace) -> int:
    scenario = load_scenario(args.scenario)
    org = build_org(scenario, _build_options(args))
    for line in render_report(scenario, org):
        emit(line)
    return 0


def _run_dump(args: argparse.Namespace) -> int:
    scenario = load_scenario(args.scenario)
    org = build_org(scenario, _build_options(args))
    corpus = _generate_with_progress(scenario, org, args)
    written = dump_corpus(corpus, args.out)
    emit(f"Wrote {written} signals to {args.out}")
    return 0


def _run_generate(args: argparse.Namespace) -> int:
    scenario = load_scenario(args.scenario)
    org = build_org(scenario, _build_options(args))
    corpus = _generate_with_progress(scenario, org, args)
    if args.dry_run:
        validated = validate_corpus(corpus)
        emit(f"Validated {validated} signals (no connection made)")
        for line in render_histogram(histogram(corpus)):
            emit(line)
        return 0
    result = run_publish(corpus, args.rate, emit)
    emit(
        f"Published {result.published} signals in {result.elapsed_seconds:.1f}s "
        f"({result.published / max(result.elapsed_seconds, 1e-9):.1f}/s)"
    )
    depths = ", ".join(
        f"{name}={depth}" for name, depth in result.queue_depths.items()
    )
    emit(f"Queue depths after drain: {depths}")
    if result.drain_seconds is None:
        emit("WARNING: source queues did not drain before the timeout", stream=sys.stderr)
    else:
        emit(f"Drained in {result.drain_seconds:.1f}s")
    emit(f"DLQ: {result.dlq_before} before, {result.dlq_after} after")
    return 0


def _selected_arcs(args: argparse.Namespace) -> list[str] | None:
    value = getattr(args, "arcs", None)
    if not value:
        return None
    return [item.strip() for item in value.split(",") if item.strip()]


def _run_unimplemented(command: str) -> int:
    emit(f"{command} is not implemented yet", stream=sys.stderr)
    return 2


def _add_scenario_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--scenario",
        default="acme-default",
        help="scenario id to load (default: acme-default)",
    )


def _add_build_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=None, help="override the scenario seed")
    parser.add_argument("--months", type=int, default=None, help="override the window length")
    parser.add_argument("--start", type=_parse_date, default=None, help="pin the window start")
    parser.add_argument("--end", type=_parse_date, default=None, help="pin the window end")
    parser.add_argument("--scale", type=float, default=None, help="scale headcount and volume")


def _add_arc_arguments(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--arcs",
        default=None,
        help="comma-separated narrative arc ids to apply (default: all)",
    )
    group.add_argument(
        "--no-arcs", action="store_true", help="disable every narrative arc"
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="simulator",
        description="Generate a synthetic organization and publish it as ActivitySignals.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser(
        "inspect", help="print the resolved organization and predicted histogram"
    )
    _add_scenario_argument(inspect_parser)

    dump_parser = subparsers.add_parser("dump", help="write the corpus to JSONL")
    _add_scenario_argument(dump_parser)
    _add_build_arguments(dump_parser)
    _add_arc_arguments(dump_parser)
    dump_parser.add_argument("--out", default="-", help="output path (default: stdout)")

    generate_parser = subparsers.add_parser(
        "generate", help="generate the corpus and publish it to RabbitMQ"
    )
    _add_scenario_argument(generate_parser)
    _add_build_arguments(generate_parser)
    _add_arc_arguments(generate_parser)
    generate_parser.add_argument("--rate", type=float, default=100.0, help="signals per second")
    generate_parser.add_argument(
        "--dry-run", action="store_true", help="validate and report without publishing"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "inspect":
            return _run_inspect(args)
        if args.command == "dump":
            return _run_dump(args)
        if args.command == "generate":
            return _run_generate(args)
        return _run_unimplemented(args.command)
    except (ScenarioError, ValueError) as exc:
        emit(str(exc), stream=sys.stderr)
        return 2
    except PublishError as exc:
        emit(str(exc), stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
