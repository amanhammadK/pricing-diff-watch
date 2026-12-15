"""Unit normalization and graduated usage-tier evaluation."""

from __future__ import annotations

import math
import re
from dataclasses import replace

from pricing_diff_watch.models import (
    PriceComponent,
    PricingItem,
    PricingSnapshot,
    Quota,
    UsageTier,
)

# Maps raw unit aliases to (canonical_unit, multiplier_to_canonical, dimension)
# Applying amount * multiplier converts a price-per-raw-unit into price-per-canonical-unit.
# Example: $0.002 per 1k_tokens -> multiplier 1000.0 -> $2.00 per 1m_tokens.
# Example: $240 per year -> multiplier 1/12 -> $20.00 per month.
_UNIT_RULES: dict[str, tuple[str, float, str]] = {
    # Recurring flat subscription units
    "month": ("month", 1.0, "subscription"),
    "mo": ("month", 1.0, "subscription"),
    "monthly": ("month", 1.0, "subscription"),
    "per_month": ("month", 1.0, "subscription"),
    "year": ("month", 1.0 / 12.0, "subscription"),
    "yr": ("month", 1.0 / 12.0, "subscription"),
    "annual": ("month", 1.0 / 12.0, "subscription"),
    "annually": ("month", 1.0 / 12.0, "subscription"),
    "per_year": ("month", 1.0 / 12.0, "subscription"),
    "quarter": ("month", 1.0 / 3.0, "subscription"),
    "quarterly": ("month", 1.0 / 3.0, "subscription"),
    "week": ("month", 52.0 / 12.0, "subscription"),
    "weekly": ("month", 52.0 / 12.0, "subscription"),
    "day": ("month", 30.0, "subscription"),
    "daily": ("month", 30.0, "subscription"),
    # Per-seat recurring units
    "seat_month": ("seat_month", 1.0, "seat"),
    "user_month": ("seat_month", 1.0, "seat"),
    "member_month": ("seat_month", 1.0, "seat"),
    "seat/month": ("seat_month", 1.0, "seat"),
    "user/month": ("seat_month", 1.0, "seat"),
    "seat/mo": ("seat_month", 1.0, "seat"),
    "user/mo": ("seat_month", 1.0, "seat"),
    "per_seat_month": ("seat_month", 1.0, "seat"),
    "seat_year": ("seat_month", 1.0 / 12.0, "seat"),
    "user_year": ("seat_month", 1.0 / 12.0, "seat"),
    "member_year": ("seat_month", 1.0 / 12.0, "seat"),
    "seat/year": ("seat_month", 1.0 / 12.0, "seat"),
    "user/year": ("seat_month", 1.0 / 12.0, "seat"),
    "seat/yr": ("seat_month", 1.0 / 12.0, "seat"),
    "user/yr": ("seat_month", 1.0 / 12.0, "seat"),
    "per_seat_year": ("seat_month", 1.0 / 12.0, "seat"),
    # LLM token units -> canonical: 1m_tokens
    "token": ("1m_tokens", 1_000_000.0, "tokens"),
    "1_token": ("1m_tokens", 1_000_000.0, "tokens"),
    "per_token": ("1m_tokens", 1_000_000.0, "tokens"),
    "1k_tokens": ("1m_tokens", 1_000.0, "tokens"),
    "1k_tok": ("1m_tokens", 1_000.0, "tokens"),
    "1000_tokens": ("1m_tokens", 1_000.0, "tokens"),
    "per_1k_tokens": ("1m_tokens", 1_000.0, "tokens"),
    "10k_tokens": ("1m_tokens", 100.0, "tokens"),
    "100k_tokens": ("1m_tokens", 10.0, "tokens"),
    "1m_tokens": ("1m_tokens", 1.0, "tokens"),
    "1m_tok": ("1m_tokens", 1.0, "tokens"),
    "million_tokens": ("1m_tokens", 1.0, "tokens"),
    "per_1m_tokens": ("1m_tokens", 1.0, "tokens"),
    "1b_tokens": ("1m_tokens", 0.001, "tokens"),
    # Request / API call units -> canonical: 1m_requests
    "request": ("1m_requests", 1_000_000.0, "requests"),
    "call": ("1m_requests", 1_000_000.0, "requests"),
    "1k_requests": ("1m_requests", 1_000.0, "requests"),
    "1k_calls": ("1m_requests", 1_000.0, "requests"),
    "10k_requests": ("1m_requests", 100.0, "requests"),
    "100k_requests": ("1m_requests", 10.0, "requests"),
    "1m_requests": ("1m_requests", 1.0, "requests"),
    "1m_calls": ("1m_requests", 1.0, "requests"),
    "per_1m_requests": ("1m_requests", 1.0, "requests"),
    "per_1k_requests": ("1m_requests", 1_000.0, "requests"),
    # Storage units -> canonical: gb_month
    "mb_month": ("gb_month", 1024.0, "storage"),
    "gb_month": ("gb_month", 1.0, "storage"),
    "gb/month": ("gb_month", 1.0, "storage"),
    "gb/mo": ("gb_month", 1.0, "storage"),
    "gb": ("gb_month", 1.0, "storage"),
    "tb_month": ("gb_month", 1.0 / 1024.0, "storage"),
    "tb/month": ("gb_month", 1.0 / 1024.0, "storage"),
    "tb/mo": ("gb_month", 1.0 / 1024.0, "storage"),
    "tb": ("gb_month", 1.0 / 1024.0, "storage"),
    # Compute time units -> canonical: hour
    "second": ("hour", 3600.0, "compute"),
    "sec": ("hour", 3600.0, "compute"),
    "vcpu_second": ("hour", 3600.0, "compute"),
    "minute": ("hour", 60.0, "compute"),
    "min": ("hour", 60.0, "compute"),
    "hour": ("hour", 1.0, "compute"),
    "hr": ("hour", 1.0, "compute"),
    "vcpu_hour": ("hour", 1.0, "compute"),
    "gpu_hour": ("hour", 1.0, "compute"),
    "instance_hour": ("hour", 1.0, "compute"),
    "compute_hour": ("hour", 1.0, "compute"),
    "compute_day": ("hour", 1.0 / 24.0, "compute"),
    "instance_month": ("hour", 1.0 / 730.0, "compute"),
}

_QUOTA_UNIT_SCALES: dict[str, tuple[str, float]] = {
    "b": ("gb", 1.0 / (1024.0**3)),
    "kb": ("gb", 1.0 / (1024.0**2)),
    "mb": ("gb", 1.0 / 1024.0),
    "gb": ("gb", 1.0),
    "tb": ("gb", 1024.0),
    "pb": ("gb", 1024.0 * 1024.0),
    "k_tokens": ("tokens", 1_000.0),
    "m_tokens": ("tokens", 1_000_000.0),
    "tokens": ("tokens", 1.0),
    "k_requests": ("requests", 1_000.0),
    "m_requests": ("requests", 1_000_000.0),
    "requests": ("requests", 1.0),
    "calls": ("requests", 1.0),
    "seats": ("seats", 1.0),
    "users": ("seats", 1.0),
    "members": ("seats", 1.0),
    "hours": ("hours", 1.0),
    "minutes": ("hours", 1.0 / 60.0),
}

_SUFFIX_MULTIPLIERS = {
    "k": 1_000.0,
    "m": 1_000_000.0,
    "b": 1_000_000_000.0,
}


def canonicalize_unit_key(raw_unit: str) -> str:
    """Clean a raw unit string into a lookup key."""
    cleaned = raw_unit.strip().lower()
    cleaned = re.sub(r"^per[\s_-]+", "", cleaned)
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = cleaned.replace("-", "_")
    return cleaned


def resolve_unit(raw_unit: str, billing_period: str = "monthly") -> tuple[str, float, str]:
    """Resolve raw unit + billing period to (canonical_unit, price_multiplier, dimension).

    If the unit is ``month``/``seat_month`` while ``billing_period`` is ``annual``
    and the raw unit is already ``year``/``seat_year``, we do not double-divide.
    """
    key = canonicalize_unit_key(raw_unit)
    if key in _UNIT_RULES:
        canonical, mult, dim = _UNIT_RULES[key]
        return canonical, mult, dim

    # Try slash-separated forms like "1k/tokens" or "user / yr"
    normalized_slash = key.replace("/", "_")
    if normalized_slash in _UNIT_RULES:
        return _UNIT_RULES[normalized_slash]

    # Handle explicit patterns like "100_tokens", "500k_requests", "1m_input_tokens"
    token_match = re.match(r"^(\d+(?:\.\d+)?)([kmb])?_(?:[a-z]+_)?tokens?$", normalized_slash)
    if token_match:
        qty = float(token_match.group(1))
        suffix = token_match.group(2)
        if suffix:
            qty *= _SUFFIX_MULTIPLIERS[suffix]
        if qty > 0:
            return ("1m_tokens", 1_000_000.0 / qty, "tokens")

    req_match = re.match(r"^(\d+(?:\.\d+)?)([kmb])?_(?:requests?|calls?)$", normalized_slash)
    if req_match:
        qty = float(req_match.group(1))
        suffix = req_match.group(2)
        if suffix:
            qty *= _SUFFIX_MULTIPLIERS[suffix]
        if qty > 0:
            return ("1m_requests", 1_000_000.0 / qty, "requests")

    # Fallback: preserve custom unit, applying annual->monthly only if explicitly annual
    bp = billing_period.strip().lower()
    if bp in {"annual", "yearly"} and key in {"flat", "base", "plan"}:
        return ("month", 1.0 / 12.0, "subscription")
    return (normalized_slash or "unit", 1.0, "custom")


def normalize_component(component: PriceComponent) -> PriceComponent:
    """Return a copy of ``component`` normalized to canonical pricing units."""
    canonical_unit, price_multiplier, _ = resolve_unit(component.unit, component.billing_period)
    normalized_amount = round(component.amount * price_multiplier, 8)

    # For tiered components, the tier upper bounds are in raw units and must be scaled inversely
    # to the price multiplier so total cost remains invariant.
    # Example: tier up_to=1000 (in 1k_tokens) at $0.002/1k_tokens ->
    # up_to=1.0 (in 1m_tokens) at $2.00/1m_tokens.
    normalized_tiers: list[UsageTier] = []
    for tier in component.tiers:
        scaled_up_to = None if tier.up_to is None else round(tier.up_to / price_multiplier, 8)
        scaled_unit_price = round(tier.unit_price * price_multiplier, 8)
        scaled_flat_fee = round(
            tier.flat_fee
            * (price_multiplier if canonical_unit in {"month", "seat_month"} else 1.0),
            8,
        )
        normalized_tiers.append(
            UsageTier(
                up_to=scaled_up_to,
                unit_price=scaled_unit_price,
                flat_fee=scaled_flat_fee,
            )
        )

    normalized_tiers.sort(key=lambda t: math.inf if t.up_to is None else t.up_to)

    return PriceComponent(
        name=component.name.strip().lower().replace(" ", "_"),
        amount=normalized_amount,
        unit=canonical_unit,
        currency=component.currency.upper(),
        billing_period=component.billing_period.strip().lower(),
        tiers=tuple(normalized_tiers),
    )


def normalize_quota(quota: Quota) -> Quota:
    """Normalize quota metric names and scale common units (e.g. TB -> GB)."""
    metric = quota.metric.strip().lower().replace(" ", "_").replace("-", "_")
    raw_unit = quota.unit.strip().lower().replace(" ", "_")

    if quota.limit is None:
        canonical_unit = _QUOTA_UNIT_SCALES.get(raw_unit, (raw_unit, 1.0))[0]
        return Quota(metric=metric, limit=None, unit=canonical_unit)

    if raw_unit in _QUOTA_UNIT_SCALES:
        canonical_unit, factor = _QUOTA_UNIT_SCALES[raw_unit]
        return Quota(metric=metric, limit=round(quota.limit * factor, 6), unit=canonical_unit)

    return Quota(metric=metric, limit=float(quota.limit), unit=raw_unit)


def normalize_item(item: PricingItem) -> PricingItem:
    """Normalize all components, quotas, and features on a pricing item."""
    components = tuple(normalize_component(c) for c in item.components)
    quotas: dict[str, Quota] = {}
    for quota in item.quotas.values():
        norm_q = normalize_quota(quota)
        quotas[norm_q.metric] = norm_q
    features = tuple(f.strip() for f in item.features if f.strip())
    return replace(
        item,
        category=item.category.strip().lower() or "saas",
        components=components,
        quotas=quotas,
        features=features,
    )


def normalize_snapshot(snapshot: PricingSnapshot) -> PricingSnapshot:
    """Return a normalized copy of an entire pricing snapshot."""
    return replace(
        snapshot,
        currency=snapshot.currency.upper(),
        items=tuple(normalize_item(item) for item in snapshot.items),
    )


def evaluate_tiered_cost(tiers: tuple[UsageTier, ...] | list[UsageTier], quantity: float) -> float:
    """Calculate total graduated cost across usage tiers for a given quantity.

    Each tier covers usage in ``(previous_upper, tier.up_to]``.
    ``flat_fee`` on a tier is added whenever usage enters that tier bracket.
    """
    if quantity <= 0 or not tiers:
        return 0.0

    ordered = sorted(tiers, key=lambda t: math.inf if t.up_to is None else t.up_to)
    total = 0.0
    previous_bound = 0.0

    for tier in ordered:
        upper = math.inf if tier.up_to is None else tier.up_to
        if quantity <= previous_bound:
            break
        if upper <= previous_bound:
            continue

        billable_in_bracket = min(quantity, upper) - previous_bound
        if billable_in_bracket > 0:
            total += tier.flat_fee + (billable_in_bracket * tier.unit_price)
        previous_bound = upper

    # If the last tier had a finite cap and quantity exceeds it, bill overage at last tier rate.
    if quantity > previous_bound and ordered:
        total += (quantity - previous_bound) * ordered[-1].unit_price

    return total


def effective_unit_price(component: PriceComponent, reference_quantity: float = 1.0) -> float:
    """Return effective normalized unit price for a flat or tiered component."""
    norm = normalize_component(component)
    if not norm.tiers:
        return norm.amount
    qty = max(reference_quantity, 1e-9)
    return evaluate_tiered_cost(norm.tiers, qty) / qty
