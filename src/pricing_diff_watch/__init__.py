"""pricing-diff-watch: structured SaaS/API pricing snapshotter, comparator, and diff CLI."""

from pricing_diff_watch.calculator import (
    calculate_workload_deltas,
    compare_providers,
    estimate_item_cost,
)
from pricing_diff_watch.differ import diff_snapshots, exceeds_hike_threshold, match_items
from pricing_diff_watch.models import (
    ChangeKind,
    ChangeSeverity,
    DiffFinding,
    PriceComponent,
    PricingItem,
    PricingSnapshot,
    Quota,
    RenamedTier,
    SnapshotDiff,
    UsageTier,
    WorkloadCostEstimate,
    WorkloadDelta,
    WorkloadProfile,
)
from pricing_diff_watch.normalizer import (
    effective_unit_price,
    evaluate_tiered_cost,
    normalize_component,
    normalize_item,
    normalize_quota,
    normalize_snapshot,
)
from pricing_diff_watch.parsers import (
    ParseError,
    extract_snapshot_from_html,
    load_snapshot,
    load_snapshot_from_dict,
    load_workload,
    load_workload_from_dict,
    parse_yaml,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ChangeKind",
    "ChangeSeverity",
    "DiffFinding",
    "ParseError",
    "PriceComponent",
    "PricingItem",
    "PricingSnapshot",
    "Quota",
    "RenamedTier",
    "SnapshotDiff",
    "UsageTier",
    "WorkloadCostEstimate",
    "WorkloadDelta",
    "WorkloadProfile",
    "calculate_workload_deltas",
    "compare_providers",
    "diff_snapshots",
    "effective_unit_price",
    "estimate_item_cost",
    "evaluate_tiered_cost",
    "exceeds_hike_threshold",
    "extract_snapshot_from_html",
    "load_snapshot",
    "load_snapshot_from_dict",
    "load_workload",
    "load_workload_from_dict",
    "match_items",
    "normalize_component",
    "normalize_item",
    "normalize_quota",
    "normalize_snapshot",
    "parse_yaml",
]
