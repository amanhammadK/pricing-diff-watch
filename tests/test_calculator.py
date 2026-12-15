"""Tests for workload cost estimation, cross-provider comparison, and bill impact."""

import pytest

from pricing_diff_watch.calculator import (
    calculate_workload_deltas,
    compare_providers,
    estimate_item_cost,
)
from pricing_diff_watch.models import WorkloadProfile
from pricing_diff_watch.parsers import load_snapshot_from_dict


def test_llm_workload_comparison_with_cached_tokens_fallback() -> None:
    snap_a = load_snapshot_from_dict(
        {
            "provider": "ProviderA",
            "captured_at": "2026-06-01T00:00:00Z",
            "items": [
                {
                    "id": "a-pro",
                    "name": "A-Pro",
                    "category": "llm",
                    "input_per_1m": 3.0,
                    "output_per_1m": 15.0,
                    "cached_input_per_1m": 0.30,
                }
            ],
        }
    )
    snap_b = load_snapshot_from_dict(
        {
            "provider": "ProviderB",
            "captured_at": "2026-06-01T00:00:00Z",
            "items": [
                {
                    "id": "b-pro",
                    "name": "B-Pro",
                    "category": "llm",
                    # No cached_input_per_1m -> cached tokens fall back to input_per_1m
                    "input_per_1m": 2.5,
                    "output_per_1m": 10.0,
                }
            ],
        }
    )

    workload = WorkloadProfile(
        name="rag-prod",
        input_tokens=20_000_000,
        cached_input_tokens=80_000_000,
        output_tokens=10_000_000,
    )

    # ProviderA: 20*3 + 80*0.30 + 10*15 = 60 + 24 + 150 = $234/mo
    # ProviderB: (20+80)*2.5 + 10*10 = 250 + 100 = $350/mo
    ranked = compare_providers([snap_a, snap_b], workload)
    assert len(ranked) == 2
    assert ranked[0].provider == "ProviderA"
    assert ranked[0].monthly_cost == pytest.approx(234.0)
    assert ranked[1].provider == "ProviderB"
    assert ranked[1].monthly_cost == pytest.approx(350.0)


def test_saas_quota_filtering_and_included_seats() -> None:
    snap = load_snapshot_from_dict(
        {
            "provider": "CollabApp",
            "captured_at": "2026-06-01T00:00:00Z",
            "items": [
                {
                    "id": "starter",
                    "name": "Starter",
                    "price_monthly": 29.0,
                    "quotas": {"seats": 5},
                },
                {
                    "id": "team",
                    "name": "Team",
                    "price_monthly": 100.0,
                    "seat_monthly": 12.0,
                    "quotas": {"included_seats": 5, "seats": 50},
                },
            ],
        }
    )
    workload = WorkloadProfile(name="engineering-15", seats=15)

    # Without include_over_quota, Starter (cap 5) is excluded
    compliant = compare_providers([snap], workload, include_over_quota=False)
    assert len(compliant) == 1
    assert compliant[0].item_id == "team"
    # Base $100 + (15 - 5) * $12 = $220
    assert compliant[0].monthly_cost == pytest.approx(220.0)

    # With include_over_quota, Starter appears second with violation noted
    all_plans = compare_providers([snap], workload, include_over_quota=True)
    assert len(all_plans) == 2
    assert all_plans[0].item_id == "team"
    assert all_plans[1].item_id == "starter"
    assert all_plans[1].fits_quotas is False
    assert "seats" in all_plans[1].quota_violations[0]


def test_billing_preference_selects_annual_rate() -> None:
    snap = load_snapshot_from_dict(
        {
            "provider": "DualBill",
            "captured_at": "2026-06-01T00:00:00Z",
            "items": [
                {
                    "id": "pro",
                    "name": "Pro",
                    "price_monthly": 50.0,
                    "price_annual": 480.0,
                }
            ],
        }
    )
    monthly_est = estimate_item_cost(
        "DualBill", snap.items[0], WorkloadProfile(name="w", billing_preference="monthly")
    )
    annual_est = estimate_item_cost(
        "DualBill", snap.items[0], WorkloadProfile(name="w", billing_preference="annual")
    )
    assert monthly_est.monthly_cost == pytest.approx(50.0)
    assert annual_est.monthly_cost == pytest.approx(40.0)
    assert annual_est.annual_cost == pytest.approx(480.0)


def test_workload_deltas_track_renamed_tier_and_new_quota_violation() -> None:
    before = load_snapshot_from_dict(
        {
            "provider": "ApiHub",
            "captured_at": "2026-01-01T00:00:00Z",
            "items": [
                {
                    "id": "pro",
                    "name": "Pro",
                    "price_monthly": 100.0,
                    "seat_monthly": 10.0,
                    "quotas": {"api_calls": 500000},
                    "features": ["SSO", "Webhooks", "SLA"],
                }
            ],
        }
    )
    after = load_snapshot_from_dict(
        {
            "provider": "ApiHub",
            "captured_at": "2026-06-01T00:00:00Z",
            "items": [
                {
                    "id": "business",
                    "name": "Business",
                    "price_monthly": 150.0,
                    "seat_monthly": 12.0,
                    "quotas": {"api_calls": 200000},
                    "features": ["SSO", "Webhooks", "SLA"],
                }
            ],
        }
    )
    workload = WorkloadProfile(name="core-team", seats=10, requests=300000)
    deltas = calculate_workload_deltas(before, after, workload)
    assert len(deltas) == 1
    d = deltas[0]
    assert d.before_item_name == "Pro"
    assert d.after_item_name == "Business"
    # Before: 100 + 10*10 = 200; After: 150 + 10*12 = 270 -> +70/mo (+840/yr, +35%)
    assert d.before_monthly == pytest.approx(200.0)
    assert d.after_monthly == pytest.approx(270.0)
    assert d.monthly_delta == pytest.approx(70.0)
    assert d.annual_delta == pytest.approx(840.0)
    assert d.pct_change == pytest.approx(35.0)
    assert len(d.new_quota_violations) == 1
