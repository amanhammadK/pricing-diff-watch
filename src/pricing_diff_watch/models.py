"""Core data models for pricing snapshots, diffs, and workload cost analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ChangeSeverity(str, Enum):
    """Severity rating for a detected pricing change."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class ChangeKind(str, Enum):
    """Category of change between two pricing snapshots."""

    PRICE_INCREASE = "price_increase"
    PRICE_DECREASE = "price_decrease"
    QUOTA_SHRINKAGE = "quota_shrinkage"
    QUOTA_EXPANSION = "quota_expansion"
    FEATURE_REMOVED = "feature_removed"
    FEATURE_ADDED = "feature_added"
    TIER_RENAMED = "tier_renamed"
    TIER_RESTRUCTURED = "tier_restructured"
    BILLING_SHIFT = "billing_shift"
    ITEM_ADDED = "item_added"
    ITEM_REMOVED = "item_removed"


@dataclass(frozen=True)
class UsageTier:
    """Single graduated pricing tier bracket.

    ``up_to`` is the inclusive upper bound of the tier in the component's unit.
    ``None`` denotes an unbounded final bracket.
    """

    up_to: float | None
    unit_price: float
    flat_fee: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "up_to": self.up_to,
            "unit_price": self.unit_price,
            "flat_fee": self.flat_fee,
        }


@dataclass(frozen=True)
class Quota:
    """Usage limit or included allowance on a plan or SKU.

    ``limit=None`` represents an unlimited allowance.
    """

    metric: str
    limit: float | None
    unit: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "limit": self.limit,
            "unit": self.unit,
        }


@dataclass(frozen=True)
class PriceComponent:
    """Individual billable line item inside a plan, SKU, or model rate."""

    name: str
    amount: float
    unit: str = "month"
    currency: str = "USD"
    billing_period: str = "monthly"
    tiers: tuple[UsageTier, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "name": self.name,
            "amount": self.amount,
            "unit": self.unit,
            "currency": self.currency,
            "billing_period": self.billing_period,
        }
        if self.tiers:
            data["tiers"] = [tier.to_dict() for tier in self.tiers]
        return data


@dataclass(frozen=True)
class PricingItem:
    """A single SaaS plan, LLM model, API tier, or cloud SKU."""

    id: str
    name: str
    category: str = "saas"
    components: tuple[PriceComponent, ...] = ()
    quotas: dict[str, Quota] = field(default_factory=dict)
    features: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "components": [c.to_dict() for c in self.components],
            "quotas": {k: v.to_dict() for k, v in self.quotas.items()},
            "features": list(self.features),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class PricingSnapshot:
    """Point-in-time structured pricing catalog for one provider."""

    provider: str
    captured_at: str
    currency: str = "USD"
    source: str = ""
    items: tuple[PricingItem, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "captured_at": self.captured_at,
            "currency": self.currency,
            "source": self.source,
            "items": [item.to_dict() for item in self.items],
        }


@dataclass(frozen=True)
class DiffFinding:
    """Single detected change between two snapshots."""

    kind: ChangeKind
    severity: ChangeSeverity
    item_id: str
    item_name: str
    field: str
    before: Any
    after: Any
    delta: float | None = None
    pct_change: float | None = None
    message: str = ""
    is_shrinkflation: bool = False
    is_effective_hike: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "severity": self.severity.value,
            "item_id": self.item_id,
            "item_name": self.item_name,
            "field": self.field,
            "before": self.before,
            "after": self.after,
            "delta": self.delta,
            "pct_change": self.pct_change,
            "message": self.message,
            "is_shrinkflation": self.is_shrinkflation,
            "is_effective_hike": self.is_effective_hike,
        }


@dataclass(frozen=True)
class RenamedTier:
    """Detected tier rename matched by structural similarity."""

    before_id: str
    before_name: str
    after_id: str
    after_name: str
    similarity: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "before_id": self.before_id,
            "before_name": self.before_name,
            "after_id": self.after_id,
            "after_name": self.after_name,
            "similarity": round(self.similarity, 4),
        }


@dataclass(frozen=True)
class SnapshotDiff:
    """Full diff result comparing two pricing snapshots."""

    provider: str
    before_captured_at: str
    after_captured_at: str
    findings: tuple[DiffFinding, ...] = ()
    renamed_tiers: tuple[RenamedTier, ...] = ()

    @property
    def price_increases(self) -> list[DiffFinding]:
        return [
            f for f in self.findings if f.kind == ChangeKind.PRICE_INCREASE or f.is_effective_hike
        ]

    @property
    def shrinkflation_findings(self) -> list[DiffFinding]:
        return [
            f for f in self.findings if f.kind == ChangeKind.QUOTA_SHRINKAGE or f.is_shrinkflation
        ]

    @property
    def removed_features(self) -> list[DiffFinding]:
        return [f for f in self.findings if f.kind == ChangeKind.FEATURE_REMOVED]

    @property
    def max_pct_increase(self) -> float:
        increases = [
            f.pct_change
            for f in self.findings
            if f.kind == ChangeKind.PRICE_INCREASE and f.pct_change is not None
        ]
        return max(increases, default=0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "before_captured_at": self.before_captured_at,
            "after_captured_at": self.after_captured_at,
            "summary": {
                "total_findings": len(self.findings),
                "price_increases": len(self.price_increases),
                "shrinkflation_events": len(self.shrinkflation_findings),
                "removed_features": len(self.removed_features),
                "renamed_tiers": len(self.renamed_tiers),
                "max_pct_increase": round(self.max_pct_increase, 2),
            },
            "renamed_tiers": [r.to_dict() for r in self.renamed_tiers],
            "findings": [f.to_dict() for f in self.findings],
        }


@dataclass(frozen=True)
class WorkloadProfile:
    """Monthly usage profile used to evaluate and compare provider costs."""

    name: str
    seats: float = 0.0
    input_tokens: float = 0.0
    output_tokens: float = 0.0
    cached_input_tokens: float = 0.0
    requests: float = 0.0
    storage_gb: float = 0.0
    compute_hours: float = 0.0
    billing_preference: str = "monthly"
    custom_usage: dict[str, float] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "seats": self.seats,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "requests": self.requests,
            "storage_gb": self.storage_gb,
            "compute_hours": self.compute_hours,
            "billing_preference": self.billing_preference,
            "custom_usage": dict(self.custom_usage),
        }


@dataclass(frozen=True)
class WorkloadCostEstimate:
    """Calculated monthly and annual cost for one item under a workload profile."""

    provider: str
    item_id: str
    item_name: str
    category: str
    currency: str
    monthly_cost: float
    annual_cost: float
    breakdown: dict[str, float] = field(default_factory=dict)
    quota_violations: tuple[str, ...] = ()

    @property
    def fits_quotas(self) -> bool:
        return len(self.quota_violations) == 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "item_id": self.item_id,
            "item_name": self.item_name,
            "category": self.category,
            "currency": self.currency,
            "monthly_cost": round(self.monthly_cost, 4),
            "annual_cost": round(self.annual_cost, 4),
            "fits_quotas": self.fits_quotas,
            "quota_violations": list(self.quota_violations),
            "breakdown": {k: round(v, 4) for k, v in self.breakdown.items()},
        }


@dataclass(frozen=True)
class WorkloadDelta:
    """Before-vs-after workload cost delta for a matched pricing item."""

    provider: str
    before_item_id: str
    before_item_name: str
    after_item_id: str
    after_item_name: str
    currency: str
    before_monthly: float
    after_monthly: float
    monthly_delta: float
    annual_delta: float
    pct_change: float | None
    new_quota_violations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "before_item_id": self.before_item_id,
            "before_item_name": self.before_item_name,
            "after_item_id": self.after_item_id,
            "after_item_name": self.after_item_name,
            "currency": self.currency,
            "before_monthly": round(self.before_monthly, 4),
            "after_monthly": round(self.after_monthly, 4),
            "monthly_delta": round(self.monthly_delta, 4),
            "annual_delta": round(self.annual_delta, 4),
            "pct_change": round(self.pct_change, 2) if self.pct_change is not None else None,
            "new_quota_violations": list(self.new_quota_violations),
        }
