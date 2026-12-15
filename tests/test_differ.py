"""Tests for snapshot diffing: hikes, shrinkflation, renamed tiers, and removed features."""

import pytest

from pricing_diff_watch.differ import diff_snapshots, exceeds_hike_threshold
from pricing_diff_watch.models import ChangeKind, ChangeSeverity
from pricing_diff_watch.parsers import load_snapshot_from_dict


def test_detects_normalized_hike_across_unit_change() -> None:
    # Before: $0.002 / 1K input tokens (= $2.00 / 1M)
    # After:  $2.50 / 1M input tokens (+25% hike!)
    before = load_snapshot_from_dict(
        {
            "provider": "TokenLab",
            "captured_at": "2026-01-01T00:00:00Z",
            "items": [
                {
                    "id": "model-x",
                    "name": "Model-X",
                    "category": "llm",
                    "input_per_1k": 0.002,
                    "output_per_1k": 0.008,
                }
            ],
        }
    )
    after = load_snapshot_from_dict(
        {
            "provider": "TokenLab",
            "captured_at": "2026-04-01T00:00:00Z",
            "items": [
                {
                    "id": "model-x",
                    "name": "Model-X",
                    "category": "llm",
                    "input_per_1m": 2.50,
                    "output_per_1m": 8.00,
                }
            ],
        }
    )
    diff = diff_snapshots(before, after)
    hikes = [f for f in diff.findings if f.kind == ChangeKind.PRICE_INCREASE]
    assert len(hikes) == 1
    assert hikes[0].field == "component:input_tokens"
    assert hikes[0].pct_change == pytest.approx(25.0)
    assert hikes[0].severity == ChangeSeverity.CRITICAL
    assert exceeds_hike_threshold(diff, threshold_pct=20.0) is True
    assert exceeds_hike_threshold(diff, threshold_pct=30.0) is False


def test_detects_silent_shrinkflation_and_unlimited_cap() -> None:
    before = load_snapshot_from_dict(
        {
            "provider": "PulseAPI",
            "captured_at": "2026-01-01T00:00:00Z",
            "items": [
                {
                    "id": "pro",
                    "name": "Pro",
                    "price_monthly": 49.0,
                    "quotas": {"api_calls": 100000, "seats": "unlimited"},
                    "features": ["SSO", "Webhooks", "Audit Logs"],
                }
            ],
        }
    )
    after = load_snapshot_from_dict(
        {
            "provider": "PulseAPI",
            "captured_at": "2026-05-01T00:00:00Z",
            "items": [
                {
                    "id": "pro",
                    "name": "Pro",
                    "price_monthly": 49.0,
                    "quotas": {"api_calls": 50000, "seats": 10},
                    "features": ["Webhooks"],
                }
            ],
        }
    )
    diff = diff_snapshots(before, after)
    shrinks = [f for f in diff.findings if f.kind == ChangeKind.QUOTA_SHRINKAGE]
    assert len(shrinks) == 2
    assert all(f.is_shrinkflation for f in shrinks)
    assert all(f.is_effective_hike for f in shrinks)

    removed_feats = {f.before for f in diff.removed_features}
    assert removed_feats == {"SSO", "Audit Logs"}
    assert exceeds_hike_threshold(diff, include_shrinkflation=True) is True


def test_detects_renamed_tier_with_simultaneous_price_hike() -> None:
    before = load_snapshot_from_dict(
        {
            "provider": "FlowOps",
            "captured_at": "2026-02-01T00:00:00Z",
            "items": [
                {
                    "id": "pro",
                    "name": "Pro",
                    "price_monthly": 50.0,
                    "quotas": {"seats": 15, "storage_gb": 100},
                    "features": ["SSO", "Webhooks", "Priority Support", "Custom Roles"],
                }
            ],
        }
    )
    after = load_snapshot_from_dict(
        {
            "provider": "FlowOps",
            "captured_at": "2026-06-01T00:00:00Z",
            "items": [
                {
                    "id": "growth",
                    "name": "Growth",
                    "price_monthly": 65.0,
                    "quotas": {"seats": 15, "storage_gb": 100},
                    "features": ["SSO", "Webhooks", "Priority Support", "Custom Roles"],
                }
            ],
        }
    )
    diff = diff_snapshots(before, after)
    assert len(diff.renamed_tiers) == 1
    assert diff.renamed_tiers[0].before_name == "Pro"
    assert diff.renamed_tiers[0].after_name == "Growth"

    hikes = [f for f in diff.findings if f.kind == ChangeKind.PRICE_INCREASE]
    assert len(hikes) == 1
    assert hikes[0].pct_change == pytest.approx(30.0)


def test_detects_tiered_usage_price_hike_and_restructuring() -> None:
    before = load_snapshot_from_dict(
        {
            "provider": "LogStream",
            "captured_at": "2026-01-01T00:00:00Z",
            "items": [
                {
                    "id": "ingest",
                    "name": "Ingest",
                    "category": "cloud",
                    "components": [
                        {
                            "name": "storage_gb",
                            "unit": "gb_month",
                            "billing_period": "usage",
                            "tiers": [
                                {"up_to": 100, "unit_price": 0.10},
                                {"up_to": None, "unit_price": 0.05},
                            ],
                        }
                    ],
                }
            ],
        }
    )
    after = load_snapshot_from_dict(
        {
            "provider": "LogStream",
            "captured_at": "2026-04-01T00:00:00Z",
            "items": [
                {
                    "id": "ingest",
                    "name": "Ingest",
                    "category": "cloud",
                    "components": [
                        {
                            "name": "storage_gb",
                            "unit": "gb_month",
                            "billing_period": "usage",
                            "tiers": [
                                {"up_to": 50, "unit_price": 0.12},
                                {"up_to": None, "unit_price": 0.08},
                            ],
                        }
                    ],
                }
            ],
        }
    )
    diff = diff_snapshots(before, after)
    kinds = {f.kind for f in diff.findings}
    assert ChangeKind.TIER_RESTRUCTURED in kinds
    assert ChangeKind.PRICE_INCREASE in kinds


def test_identical_snapshots_produce_empty_diff() -> None:
    snap = load_snapshot_from_dict(
        {
            "provider": "SteadySaaS",
            "captured_at": "2026-01-01T00:00:00Z",
            "items": [{"id": "basic", "name": "Basic", "price_monthly": 20.0}],
        }
    )
    diff = diff_snapshots(snap, snap)
    assert len(diff.findings) == 0
    assert diff.max_pct_increase == 0.0
