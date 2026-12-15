"""Command-line interface for pricing-diff-watch."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from pricing_diff_watch import __version__
from pricing_diff_watch.calculator import calculate_workload_deltas, compare_providers
from pricing_diff_watch.differ import diff_snapshots, exceeds_hike_threshold
from pricing_diff_watch.normalizer import normalize_snapshot
from pricing_diff_watch.parsers import ParseError, load_snapshot, load_workload
from pricing_diff_watch.reporter import (
    format_compare_json,
    format_compare_markdown,
    format_compare_text,
    format_diff_json,
    format_diff_markdown,
    format_diff_text,
    format_impact_json,
    format_impact_markdown,
    format_impact_text,
    format_snapshot_json,
    format_snapshot_text,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_ALERT = 2


def _write_output(content: str, output_path: str | None) -> None:
    if output_path:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content + "\n", encoding="utf-8")
    else:
        print(content)


def _cmd_extract(args: argparse.Namespace) -> int:
    snap = load_snapshot(
        args.input,
        provider_override=args.provider,
        category_override=args.category,
    )
    if args.normalize:
        snap = normalize_snapshot(snap)
    out = format_snapshot_json(snap) if args.format == "json" else format_snapshot_text(snap)
    _write_output(out, args.output)
    return EXIT_OK


def _cmd_normalize(args: argparse.Namespace) -> int:
    snap = load_snapshot(args.snapshot, provider_override=args.provider)
    norm = normalize_snapshot(snap)
    out = format_snapshot_json(norm) if args.format == "json" else format_snapshot_text(norm)
    _write_output(out, args.output)
    return EXIT_OK


def _cmd_diff(args: argparse.Namespace) -> int:
    before = load_snapshot(args.before)
    after = load_snapshot(args.after)
    result = diff_snapshots(
        before,
        after,
        rename_threshold=args.rename_threshold,
    )
    if args.format == "json":
        out = format_diff_json(result)
    elif args.format == "markdown":
        out = format_diff_markdown(result)
    else:
        out = format_diff_text(result)
    _write_output(out, args.output)

    if args.fail_on_hike or args.fail_on_shrinkflation:
        triggered = False
        if args.fail_on_hike and exceeds_hike_threshold(
            result,
            threshold_pct=args.threshold,
            include_shrinkflation=args.fail_on_shrinkflation,
        ):
            triggered = True
        elif args.fail_on_shrinkflation and len(result.shrinkflation_findings) > 0:
            triggered = True
        if triggered:
            return EXIT_ALERT
    return EXIT_OK


def _cmd_compare(args: argparse.Namespace) -> int:
    workload = load_workload(args.workload)
    snapshots = [load_snapshot(p) for p in args.snapshots]
    estimates = compare_providers(
        snapshots,
        workload,
        include_over_quota=args.include_over_quota,
        category=args.category,
    )
    if args.format == "json":
        out = format_compare_json(workload, estimates)
    elif args.format == "markdown":
        out = format_compare_markdown(workload, estimates)
    else:
        out = format_compare_text(workload, estimates)
    _write_output(out, args.output)
    return EXIT_OK


def _cmd_impact(args: argparse.Namespace) -> int:
    before = load_snapshot(args.before)
    after = load_snapshot(args.after)
    workload = load_workload(args.workload)
    deltas = calculate_workload_deltas(
        before,
        after,
        workload,
        rename_threshold=args.rename_threshold,
    )
    if args.format == "json":
        out = format_impact_json(workload, deltas)
    elif args.format == "markdown":
        out = format_impact_markdown(workload, deltas)
    else:
        out = format_impact_text(workload, deltas)
    _write_output(out, args.output)

    if args.fail_on_increase:
        if any(d.monthly_delta > 0 or len(d.new_quota_violations) > 0 for d in deltas):
            return EXIT_ALERT
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pricing-diff-watch",
        description=(
            "Structured SaaS/API pricing-table snapshotter, normalized per-unit cost "
            "comparator, and silent price-hike diff CLI."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # extract
    p_extract = subparsers.add_parser(
        "extract",
        help="Extract a structured pricing snapshot from an HTML pricing table or card page.",
    )
    p_extract.add_argument("input", help="Path to HTML pricing page file.")
    p_extract.add_argument("--provider", default=None, help="Provider name override.")
    p_extract.add_argument(
        "--category",
        default="saas",
        choices=["saas", "llm", "cloud", "api"],
        help="Item category label (default: saas).",
    )
    p_extract.add_argument(
        "--normalize",
        action="store_true",
        help="Normalize extracted units to canonical bases before output.",
    )
    p_extract.add_argument(
        "--format",
        choices=["json", "text"],
        default="json",
        help="Output format (default: json).",
    )
    p_extract.add_argument("-o", "--output", default=None, help="Write output to file.")
    p_extract.set_defaults(func=_cmd_extract)

    # normalize
    p_norm = subparsers.add_parser(
        "normalize",
        help="Load a JSON, YAML, or HTML snapshot and normalize all rates and quotas.",
    )
    p_norm.add_argument("snapshot", help="Path to snapshot file (.json, .yaml, .yml, .html).")
    p_norm.add_argument("--provider", default=None, help="Override provider name.")
    p_norm.add_argument(
        "--format",
        choices=["json", "text"],
        default="text",
        help="Output format (default: text).",
    )
    p_norm.add_argument("-o", "--output", default=None, help="Write output to file.")
    p_norm.set_defaults(func=_cmd_normalize)

    # diff
    p_diff = subparsers.add_parser(
        "diff",
        help=(
            "Diff two snapshots to flag price hikes, shrinkflation, renames, and removed features."
        ),
    )
    p_diff.add_argument("before", help="Baseline snapshot path (.json, .yaml, .yml, .html).")
    p_diff.add_argument("after", help="Updated snapshot path (.json, .yaml, .yml, .html).")
    p_diff.add_argument(
        "--format",
        choices=["text", "json", "markdown"],
        default="text",
        help="Output format (default: text).",
    )
    p_diff.add_argument(
        "--rename-threshold",
        type=float,
        default=0.50,
        help="Minimum structural similarity [0.0-1.0] to match renamed tiers (default: 0.50).",
    )
    p_diff.add_argument(
        "--fail-on-hike",
        action="store_true",
        help="Exit with code 2 if any price increase exceeds --threshold.",
    )
    p_diff.add_argument(
        "--fail-on-shrinkflation",
        action="store_true",
        help="Exit with code 2 if any quota shrinkage or feature removal is detected.",
    )
    p_diff.add_argument(
        "--threshold",
        type=float,
        default=0.0,
        help="Minimum percentage price increase to trigger --fail-on-hike (default: 0.0).",
    )
    p_diff.add_argument("-o", "--output", default=None, help="Write output to file.")
    p_diff.set_defaults(func=_cmd_diff)

    # compare
    p_cmp = subparsers.add_parser(
        "compare",
        help="Compare monthly and annual workload costs across one or more provider snapshots.",
    )
    p_cmp.add_argument(
        "-w",
        "--workload",
        required=True,
        help="Path to workload profile (.json or .yaml).",
    )
    p_cmp.add_argument(
        "snapshots",
        nargs="+",
        help="One or more provider snapshot paths (.json, .yaml, .html).",
    )
    p_cmp.add_argument(
        "--category",
        default=None,
        help="Filter items to a single category (saas, llm, cloud, api).",
    )
    p_cmp.add_argument(
        "--include-over-quota",
        action="store_true",
        help="Include plans whose quotas are exceeded by the workload.",
    )
    p_cmp.add_argument(
        "--format",
        choices=["text", "json", "markdown"],
        default="text",
        help="Output format (default: text).",
    )
    p_cmp.add_argument("-o", "--output", default=None, help="Write output to file.")
    p_cmp.set_defaults(func=_cmd_compare)

    # impact
    p_imp = subparsers.add_parser(
        "impact",
        help="Calculate exact before-vs-after monthly and annual bill deltas for a workload.",
    )
    p_imp.add_argument("before", help="Baseline snapshot path.")
    p_imp.add_argument("after", help="Updated snapshot path.")
    p_imp.add_argument(
        "-w",
        "--workload",
        required=True,
        help="Path to workload profile (.json or .yaml).",
    )
    p_imp.add_argument(
        "--rename-threshold",
        type=float,
        default=0.50,
        help="Minimum structural similarity to match renamed tiers (default: 0.50).",
    )
    p_imp.add_argument(
        "--fail-on-increase",
        action="store_true",
        help="Exit with code 2 if any matched plan increases in cost or hits a new quota cap.",
    )
    p_imp.add_argument(
        "--format",
        choices=["text", "json", "markdown"],
        default="text",
        help="Output format (default: text).",
    )
    p_imp.add_argument("-o", "--output", default=None, help="Write output to file.")
    p_imp.set_defaults(func=_cmd_impact)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except ParseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
