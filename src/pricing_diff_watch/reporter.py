"""Text, Markdown, and JSON reporters for snapshots, diffs, and workload comparisons."""

from __future__ import annotations

import json
from typing import Sequence

from pricing_diff_watch.models import (
    PricingSnapshot,
    SnapshotDiff,
    WorkloadCostEstimate,
    WorkloadDelta,
    WorkloadProfile,
)


def _format_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(cell))

    def fmt_row(cells: Sequence[str]) -> str:
        return " | ".join(cell.ljust(widths[i]) for i, cell in enumerate(cells))

    sep = "-+-".join("-" * w for w in widths)
    lines = [fmt_row(headers), sep]
    lines.extend(fmt_row(r) for r in rows)
    return "\n".join(lines)


def _format_md_table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        escaped = [cell.replace("|", "\\|") for cell in row]
        lines.append("| " + " | ".join(escaped) + " |")
    return "\n".join(lines)


def format_snapshot_json(snapshot: PricingSnapshot) -> str:
    return json.dumps(snapshot.to_dict(), indent=2)


def format_snapshot_text(snapshot: PricingSnapshot) -> str:
    lines = [
        f"Provider:    {snapshot.provider}",
        f"Captured At: {snapshot.captured_at}",
        f"Currency:    {snapshot.currency}",
        f"Items:       {len(snapshot.items)}",
        "",
    ]
    rows: list[list[str]] = []
    for item in snapshot.items:
        comp_str = (
            ", ".join(
                f"{c.name}={c.amount:g}/{c.unit}" + (" [tiered]" if c.tiers else "")
                for c in item.components
            )
            or "-"
        )
        quota_str = (
            ", ".join(
                f"{k}={'unlimited' if q.limit is None else f'{q.limit:g}'}"
                + (f" {q.unit}" if q.unit else "")
                for k, q in sorted(item.quotas.items())
            )
            or "-"
        )
        rows.append([item.id, item.name, item.category, comp_str, quota_str])

    lines.append(_format_table(["ID", "Name", "Category", "Normalized Rates", "Quotas"], rows))
    return "\n".join(lines)


def format_diff_json(diff: SnapshotDiff) -> str:
    return json.dumps(diff.to_dict(), indent=2)


def format_diff_text(diff: SnapshotDiff) -> str:
    lines = [
        f"Pricing Diff Report: {diff.provider}",
        f"Window: {diff.before_captured_at} -> {diff.after_captured_at}",
        (
            f"Summary: {len(diff.findings)} change(s) | "
            f"{len(diff.price_increases)} price hike(s) | "
            f"{len(diff.shrinkflation_findings)} shrinkflation event(s) | "
            f"{len(diff.removed_features)} removed feature(s) | "
            f"{len(diff.renamed_tiers)} renamed tier(s)"
        ),
        "",
    ]
    if not diff.findings:
        lines.append("No pricing, quota, or feature changes detected.")
        return "\n".join(lines)

    rows: list[list[str]] = []
    for f in diff.findings:
        pct = f"{f.pct_change:+.1f}%" if f.pct_change is not None else "-"
        flags: list[str] = []
        if f.is_effective_hike:
            flags.append("HIKE")
        if f.is_shrinkflation:
            flags.append("SHRINKFLATION")
        rows.append(
            [
                f.severity.value.upper(),
                f.kind.value,
                f.item_name,
                pct,
                ",".join(flags) if flags else "-",
                f.message,
            ]
        )

    lines.append(
        _format_table(["Severity", "Kind", "Plan/SKU", "Change", "Flags", "Details"], rows)
    )
    return "\n".join(lines)


def format_diff_markdown(diff: SnapshotDiff) -> str:
    lines = [
        f"## Pricing Diff: {diff.provider}",
        "",
        f"- **Window:** `{diff.before_captured_at}` -> `{diff.after_captured_at}`",
        f"- **Price increases:** {len(diff.price_increases)}",
        f"- **Shrinkflation events:** {len(diff.shrinkflation_findings)}",
        f"- **Removed features:** {len(diff.removed_features)}",
        f"- **Renamed tiers:** {len(diff.renamed_tiers)}",
        "",
    ]
    if not diff.findings:
        lines.append("No changes detected.")
        return "\n".join(lines)

    rows: list[list[str]] = []
    for f in diff.findings:
        pct = f"{f.pct_change:+.1f}%" if f.pct_change is not None else "-"
        rows.append([f.severity.value.upper(), f.kind.value, f.item_name, pct, f.message])

    lines.append(_format_md_table(["Severity", "Kind", "Plan/SKU", "Change", "Details"], rows))
    return "\n".join(lines)


def format_compare_json(
    workload: WorkloadProfile,
    estimates: Sequence[WorkloadCostEstimate],
) -> str:
    cheapest = estimates[0].monthly_cost if estimates else None
    payload = {
        "workload": workload.to_dict(),
        "results": [
            {
                **est.to_dict(),
                "delta_vs_cheapest_monthly": (
                    round(est.monthly_cost - cheapest, 4) if cheapest is not None else 0.0
                ),
            }
            for est in estimates
        ],
    }
    return json.dumps(payload, indent=2)


def format_compare_text(
    workload: WorkloadProfile,
    estimates: Sequence[WorkloadCostEstimate],
) -> str:
    lines = [
        f"Workload Cost Comparison: {workload.name}",
        f"Billing Preference: {workload.billing_preference}",
        "",
    ]
    if not estimates:
        lines.append("No eligible plans matched the workload and quota constraints.")
        return "\n".join(lines)

    cheapest = estimates[0].monthly_cost
    rows: list[list[str]] = []
    for rank, est in enumerate(estimates, start=1):
        delta = est.monthly_cost - cheapest
        delta_str = "baseline" if rank == 1 else f"+{delta:,.2f}"
        status = "OK" if est.fits_quotas else f"OVER QUOTA ({'; '.join(est.quota_violations)})"
        rows.append(
            [
                str(rank),
                est.provider,
                est.item_name,
                f"{est.currency} {est.monthly_cost:,.2f}",
                f"{est.currency} {est.annual_cost:,.2f}",
                delta_str,
                status,
            ]
        )

    lines.append(
        _format_table(
            ["Rank", "Provider", "Plan/SKU", "Monthly", "Annual", "Vs Cheapest", "Quota Status"],
            rows,
        )
    )
    return "\n".join(lines)


def format_compare_markdown(
    workload: WorkloadProfile,
    estimates: Sequence[WorkloadCostEstimate],
) -> str:
    lines = [
        f"## Workload Cost Comparison: {workload.name}",
        "",
    ]
    if not estimates:
        lines.append("No eligible plans matched the workload and quota constraints.")
        return "\n".join(lines)

    cheapest = estimates[0].monthly_cost
    rows: list[list[str]] = []
    for rank, est in enumerate(estimates, start=1):
        delta = est.monthly_cost - cheapest
        delta_str = "baseline" if rank == 1 else f"+{delta:,.2f}"
        status = "OK" if est.fits_quotas else "OVER QUOTA"
        rows.append(
            [
                str(rank),
                est.provider,
                est.item_name,
                f"{est.currency} {est.monthly_cost:,.2f}",
                f"{est.currency} {est.annual_cost:,.2f}",
                delta_str,
                status,
            ]
        )
    lines.append(
        _format_md_table(
            ["Rank", "Provider", "Plan/SKU", "Monthly", "Annual", "Vs Cheapest", "Quota"],
            rows,
        )
    )
    return "\n".join(lines)


def format_impact_json(workload: WorkloadProfile, deltas: Sequence[WorkloadDelta]) -> str:
    return json.dumps(
        {
            "workload": workload.to_dict(),
            "deltas": [d.to_dict() for d in deltas],
        },
        indent=2,
    )


def format_impact_text(workload: WorkloadProfile, deltas: Sequence[WorkloadDelta]) -> str:
    lines = [
        f"Workload Bill Impact: {workload.name}",
        "",
    ]
    if not deltas:
        lines.append("No matched plans found between snapshots.")
        return "\n".join(lines)

    rows: list[list[str]] = []
    for d in deltas:
        label = (
            d.after_item_name
            if d.before_item_name == d.after_item_name
            else f"{d.before_item_name} -> {d.after_item_name}"
        )
        pct = f"{d.pct_change:+.1f}%" if d.pct_change is not None else "-"
        viol = "; ".join(d.new_quota_violations) if d.new_quota_violations else "-"
        rows.append(
            [
                label,
                f"{d.currency} {d.before_monthly:,.2f}",
                f"{d.currency} {d.after_monthly:,.2f}",
                f"{d.monthly_delta:+,.2f}",
                f"{d.annual_delta:+,.2f}",
                pct,
                viol,
            ]
        )

    lines.append(
        _format_table(
            [
                "Plan/SKU",
                "Before/Mo",
                "After/Mo",
                "Delta/Mo",
                "Delta/Yr",
                "Pct",
                "New Quota Violations",
            ],
            rows,
        )
    )
    return "\n".join(lines)


def format_impact_markdown(workload: WorkloadProfile, deltas: Sequence[WorkloadDelta]) -> str:
    lines = [f"## Workload Bill Impact: {workload.name}", ""]
    if not deltas:
        lines.append("No matched plans found between snapshots.")
        return "\n".join(lines)

    rows: list[list[str]] = []
    for d in deltas:
        label = (
            d.after_item_name
            if d.before_item_name == d.after_item_name
            else f"{d.before_item_name} -> {d.after_item_name}"
        )
        pct = f"{d.pct_change:+.1f}%" if d.pct_change is not None else "-"
        rows.append(
            [
                label,
                f"{d.currency} {d.before_monthly:,.2f}",
                f"{d.currency} {d.after_monthly:,.2f}",
                f"{d.monthly_delta:+,.2f}",
                f"{d.annual_delta:+,.2f}",
                pct,
            ]
        )
    lines.append(
        _format_md_table(
            ["Plan/SKU", "Before/Mo", "After/Mo", "Delta/Mo", "Delta/Yr", "Pct"],
            rows,
        )
    )
    return "\n".join(lines)
