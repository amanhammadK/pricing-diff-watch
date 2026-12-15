"""Workload cost calculation, cross-provider comparison, and before/after bill impact."""

from __future__ import annotations

from pricing_diff_watch.differ import match_items
from pricing_diff_watch.models import (
    PriceComponent,
    PricingItem,
    PricingSnapshot,
    WorkloadCostEstimate,
    WorkloadDelta,
    WorkloadProfile,
)
from pricing_diff_watch.normalizer import evaluate_tiered_cost, normalize_item, normalize_snapshot


def _select_preferred_components(
    components: tuple[PriceComponent, ...],
    billing_preference: str,
) -> list[PriceComponent]:
    """Resolve duplicate components that differ only by billing_period (monthly vs annual)."""
    pref = billing_preference.strip().lower()
    grouped: dict[tuple[str, str], list[PriceComponent]] = {}
    for comp in components:
        grouped.setdefault((comp.name, comp.unit), []).append(comp)

    selected: list[PriceComponent] = []
    for candidates in grouped.values():
        if len(candidates) == 1:
            selected.append(candidates[0])
            continue
        chosen = next((c for c in candidates if c.billing_period == pref), candidates[0])
        selected.append(chosen)
    return selected


def _component_quantity(
    comp: PriceComponent,
    workload: WorkloadProfile,
    has_cached_component: bool,
    item: PricingItem,
) -> float:
    """Map a normalized price component to its billable quantity in canonical units."""
    name = comp.name
    unit = comp.unit

    if unit == "month":
        return 1.0

    if unit == "seat_month" or name in {"seat", "seats", "user", "users"}:
        included = 0.0
        if "included_seats" in item.quotas and item.quotas["included_seats"].limit is not None:
            included = item.quotas["included_seats"].limit
        return max(0.0, workload.seats - included)

    if unit == "1m_tokens":
        if name in {"input_tokens", "input", "prompt_tokens"}:
            tok = workload.input_tokens
            if not has_cached_component:
                tok += workload.cached_input_tokens
            return tok / 1_000_000.0
        if name in {"output_tokens", "output", "completion_tokens"}:
            return workload.output_tokens / 1_000_000.0
        if name in {"cached_input_tokens", "cached_tokens", "cache_read_tokens"}:
            return workload.cached_input_tokens / 1_000_000.0
        total_tok = workload.input_tokens + workload.output_tokens + workload.cached_input_tokens
        return total_tok / 1_000_000.0

    if unit == "1m_requests" or name in {"requests", "api_calls", "calls"}:
        included_req = 0.0
        for key in ("included_requests", "included_api_calls"):
            if key in item.quotas and item.quotas[key].limit is not None:
                included_req = item.quotas[key].limit
                break
        billable = max(0.0, workload.requests - included_req)
        return billable / 1_000_000.0 if unit == "1m_requests" else billable

    if unit == "gb_month" or name in {"storage", "storage_gb"}:
        included_gb = 0.0
        if (
            "included_storage_gb" in item.quotas
            and item.quotas["included_storage_gb"].limit is not None
        ):
            included_gb = item.quotas["included_storage_gb"].limit
        return max(0.0, workload.storage_gb - included_gb)

    if unit == "hour" or name in {"compute", "compute_hours", "instance_hours", "gpu_hours"}:
        included_hrs = 0.0
        if (
            "included_compute_hours" in item.quotas
            and item.quotas["included_compute_hours"].limit is not None
        ):
            included_hrs = item.quotas["included_compute_hours"].limit
        return max(0.0, workload.compute_hours - included_hrs)

    if name in workload.custom_usage:
        return max(0.0, workload.custom_usage[name])

    return 0.0


def _check_quota_violations(item: PricingItem, workload: WorkloadProfile) -> list[str]:
    """Validate whether a workload fits within all finite plan quotas."""
    violations: list[str] = []
    usage_aliases: dict[str, float] = {
        "seats": workload.seats,
        "users": workload.seats,
        "members": workload.seats,
        "requests": workload.requests,
        "api_calls": workload.requests,
        "calls": workload.requests,
        "storage": workload.storage_gb,
        "storage_gb": workload.storage_gb,
        "compute_hours": workload.compute_hours,
        "input_tokens": workload.input_tokens,
        "output_tokens": workload.output_tokens,
        "tokens": workload.input_tokens + workload.output_tokens + workload.cached_input_tokens,
    }
    usage_aliases.update(workload.custom_usage)

    for metric, quota in sorted(item.quotas.items()):
        if metric.startswith("included_") or quota.limit is None:
            continue
        if metric in usage_aliases:
            required = usage_aliases[metric]
            if required > quota.limit:
                unit_suffix = f" {quota.unit}" if quota.unit else ""
                violations.append(
                    f"{metric}: workload needs {required:g}{unit_suffix}, "
                    f"plan caps at {quota.limit:g}{unit_suffix}"
                )
    return violations


def estimate_item_cost(
    provider: str,
    item: PricingItem,
    workload: WorkloadProfile,
    currency: str = "USD",
) -> WorkloadCostEstimate:
    """Compute monthly and annual cost of one PricingItem under a WorkloadProfile."""
    norm_item = normalize_item(item)
    components = _select_preferred_components(norm_item.components, workload.billing_preference)

    has_cached_component = any(
        c.name in {"cached_input_tokens", "cached_tokens", "cache_read_tokens"} for c in components
    )

    breakdown: dict[str, float] = {}
    monthly_total = 0.0
    resolved_currency = currency.upper()

    for comp in components:
        resolved_currency = comp.currency or resolved_currency
        qty = _component_quantity(comp, workload, has_cached_component, norm_item)
        if comp.tiers:
            cost = evaluate_tiered_cost(comp.tiers, qty)
        else:
            cost = comp.amount * qty
        breakdown[comp.name] = round(breakdown.get(comp.name, 0.0) + cost, 6)
        monthly_total += cost

    violations = _check_quota_violations(norm_item, workload)
    return WorkloadCostEstimate(
        provider=provider,
        item_id=norm_item.id,
        item_name=norm_item.name,
        category=norm_item.category,
        currency=resolved_currency,
        monthly_cost=round(monthly_total, 4),
        annual_cost=round(monthly_total * 12.0, 4),
        breakdown=breakdown,
        quota_violations=tuple(violations),
    )


def compare_providers(
    snapshots: list[PricingSnapshot] | tuple[PricingSnapshot, ...],
    workload: WorkloadProfile,
    include_over_quota: bool = False,
    category: str | None = None,
) -> list[WorkloadCostEstimate]:
    """Estimate and rank workload costs across all items in one or more provider snapshots."""
    estimates: list[WorkloadCostEstimate] = []
    cat_filter = category.strip().lower() if category else None

    for snap in snapshots:
        norm_snap = normalize_snapshot(snap)
        for item in norm_snap.items:
            if cat_filter and item.category != cat_filter:
                continue
            est = estimate_item_cost(
                provider=norm_snap.provider,
                item=item,
                workload=workload,
                currency=norm_snap.currency,
            )
            if include_over_quota or est.fits_quotas:
                estimates.append(est)

    # Sort compliant plans first, then cheapest monthly cost, then provider/item name
    estimates.sort(
        key=lambda e: (
            0 if e.fits_quotas else 1,
            e.monthly_cost,
            e.provider.lower(),
            e.item_name.lower(),
        )
    )
    return estimates


def calculate_workload_deltas(
    before: PricingSnapshot,
    after: PricingSnapshot,
    workload: WorkloadProfile,
    rename_threshold: float = 0.50,
) -> list[WorkloadDelta]:
    """Compute exact before-vs-after monthly and annual cost deltas for matched plans."""
    norm_before = normalize_snapshot(before)
    norm_after = normalize_snapshot(after)
    matched, _, _ = match_items(
        norm_before.items,
        norm_after.items,
        rename_threshold=rename_threshold,
    )

    deltas: list[WorkloadDelta] = []
    provider = norm_after.provider or norm_before.provider

    for b_item, a_item, _ in matched:
        est_before = estimate_item_cost(
            provider=provider,
            item=b_item,
            workload=workload,
            currency=norm_before.currency,
        )
        est_after = estimate_item_cost(
            provider=provider,
            item=a_item,
            workload=workload,
            currency=norm_after.currency,
        )
        monthly_delta = round(est_after.monthly_cost - est_before.monthly_cost, 4)
        annual_delta = round(monthly_delta * 12.0, 4)
        if abs(est_before.monthly_cost) < 1e-12:
            pct = 0.0 if abs(est_after.monthly_cost) < 1e-12 else 100.0
        else:
            pct = round((monthly_delta / est_before.monthly_cost) * 100.0, 2)

        before_viol_set = set(est_before.quota_violations)
        new_violations = tuple(v for v in est_after.quota_violations if v not in before_viol_set)

        deltas.append(
            WorkloadDelta(
                provider=provider,
                before_item_id=b_item.id,
                before_item_name=b_item.name,
                after_item_id=a_item.id,
                after_item_name=a_item.name,
                currency=est_after.currency,
                before_monthly=est_before.monthly_cost,
                after_monthly=est_after.monthly_cost,
                monthly_delta=monthly_delta,
                annual_delta=annual_delta,
                pct_change=pct,
                new_quota_violations=new_violations,
            )
        )

    deltas.sort(key=lambda d: (-d.monthly_delta, d.after_item_name.lower()))
    return deltas
