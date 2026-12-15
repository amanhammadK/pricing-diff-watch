"""Tests for unit normalization and graduated usage-tier math."""

import pytest

from pricing_diff_watch.models import PriceComponent, Quota, UsageTier
from pricing_diff_watch.normalizer import (
    effective_unit_price,
    evaluate_tiered_cost,
    normalize_component,
    normalize_quota,
)


def test_normalize_annual_to_monthly_subscription() -> None:
    comp = PriceComponent(name="base", amount=240.0, unit="year", billing_period="annual")
    norm = normalize_component(comp)
    assert norm.unit == "month"
    assert norm.amount == pytest.approx(20.0)


def test_normalize_seat_year_to_seat_month() -> None:
    comp = PriceComponent(name="seat", amount=180.0, unit="user/yr", billing_period="annual")
    norm = normalize_component(comp)
    assert norm.unit == "seat_month"
    assert norm.amount == pytest.approx(15.0)


def test_normalize_1k_tokens_to_1m_tokens() -> None:
    comp = PriceComponent(
        name="input_tokens",
        amount=0.0025,
        unit="1k_tokens",
        billing_period="usage",
    )
    norm = normalize_component(comp)
    assert norm.unit == "1m_tokens"
    assert norm.amount == pytest.approx(2.5)


def test_normalize_storage_tb_to_gb_month() -> None:
    comp = PriceComponent(name="storage_gb", amount=20.48, unit="tb_month", billing_period="usage")
    norm = normalize_component(comp)
    assert norm.unit == "gb_month"
    assert norm.amount == pytest.approx(0.02)


def test_normalize_quota_scales_tb_to_gb() -> None:
    q = Quota(metric="Storage Limit", limit=2.0, unit="TB")
    norm = normalize_quota(q)
    assert norm.metric == "storage_limit"
    assert norm.unit == "gb"
    assert norm.limit == pytest.approx(2048.0)


def test_evaluate_graduated_usage_tiers() -> None:
    tiers = (
        UsageTier(up_to=10.0, unit_price=5.0, flat_fee=0.0),
        UsageTier(up_to=50.0, unit_price=3.0, flat_fee=0.0),
        UsageTier(up_to=None, unit_price=1.5, flat_fee=0.0),
    )
    # 10*5 + 40*3 + 20*1.5 = 50 + 120 + 30 = 200
    assert evaluate_tiered_cost(tiers, 70.0) == pytest.approx(200.0)
    assert evaluate_tiered_cost(tiers, 5.0) == pytest.approx(25.0)
    assert evaluate_tiered_cost(tiers, 0.0) == pytest.approx(0.0)


def test_normalize_tiered_1k_tokens_preserves_total_cost() -> None:
    # 1000 units of 1k_tokens = 1M tokens at $0.004/1k (= $4/1M),
    # above 1M tokens at $0.002/1k (= $2/1M).
    comp = PriceComponent(
        name="input_tokens",
        amount=0.004,
        unit="1k_tokens",
        billing_period="usage",
        tiers=(
            UsageTier(up_to=1000.0, unit_price=0.004),
            UsageTier(up_to=None, unit_price=0.002),
        ),
    )
    norm = normalize_component(comp)
    assert norm.unit == "1m_tokens"
    assert norm.tiers[0].up_to == pytest.approx(1.0)
    assert norm.tiers[0].unit_price == pytest.approx(4.0)
    assert norm.tiers[1].unit_price == pytest.approx(2.0)
    # 3M tokens = 1*4 + 2*2 = $8 -> effective unit price $8/3
    assert effective_unit_price(comp, reference_quantity=3.0) == pytest.approx(8.0 / 3.0)
