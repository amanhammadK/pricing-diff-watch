"""Tests for JSON, pure-stdlib YAML, and HTML pricing table/card parsers."""

from pathlib import Path

import pytest

from pricing_diff_watch.parsers import (
    ParseError,
    extract_snapshot_from_html,
    load_snapshot,
    load_workload,
    parse_price_expression,
    parse_yaml,
)


def test_parse_yaml_nested_snapshot(tmp_path: Path) -> None:
    yaml_text = """
# Snapshot comment
provider: AcmeCloud
captured_at: "2026-01-15T00:00:00Z"
currency: USD
items:
  - id: pro
    name: Pro
    category: saas
    components:
      - name: base
        amount: 49.0
        unit: month
        billing_period: monthly
      - name: seat
        amount: 15
        unit: seat_month
        billing_period: monthly
    quotas:
      seats: 25
      api_calls: 100000
      storage_gb: unlimited
    features:
      - SSO
      - Audit Logs
      - "Priority Support: 24/7"
"""
    snap_path = tmp_path / "acme.yaml"
    snap_path.write_text(yaml_text, encoding="utf-8")

    snap = load_snapshot(snap_path)
    assert snap.provider == "AcmeCloud"
    assert len(snap.items) == 1
    pro = snap.items[0]
    assert pro.id == "pro"
    assert len(pro.components) == 2
    assert pro.quotas["seats"].limit == pytest.approx(25.0)
    assert pro.quotas["storage_gb"].limit is None
    assert "Priority Support: 24/7" in pro.features


def test_parse_yaml_inline_collections_and_scalars() -> None:
    doc = parse_yaml(
        """
        flags: [true, false, null, 42, 3.14, "quoted: text"]
        meta: {env: prod, region: us-east-1}
        """
    )
    assert doc["flags"] == [True, False, None, 42, 3.14, "quoted: text"]
    assert doc["meta"] == {"env": "prod", "region": "us-east-1"}


def test_parse_price_expression_variants() -> None:
    c1 = parse_price_expression("$29/seat/mo")
    assert c1 is not None
    assert c1.amount == pytest.approx(29.0)
    assert c1.unit == "seat_month"

    c2 = parse_price_expression("$2.50 / 1M tokens")
    assert c2 is not None
    assert c2.amount == pytest.approx(2.5)
    assert c2.unit == "1m_tokens"

    c3 = parse_price_expression("Free forever")
    assert c3 is not None
    assert c3.amount == pytest.approx(0.0)

    assert parse_price_expression("Contact sales") is None


def test_extract_llm_row_table_from_html() -> None:
    html = """
    <html><body>
      <table>
        <thead>
          <tr>
            <th>Model</th>
            <th>Input / 1M tokens</th>
            <th>Output / 1M tokens</th>
            <th>Context Window</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>Nova-Fast</td>
            <td>$0.40</td>
            <td>$1.60</td>
            <td>128K tokens</td>
          </tr>
          <tr>
            <td>Nova-Pro</td>
            <td>$3.00</td>
            <td>$12.00</td>
            <td>200K tokens</td>
          </tr>
        </tbody>
      </table>
    </body></html>
    """
    snap = extract_snapshot_from_html(html, provider="NovaAI", category="llm")
    assert snap.provider == "NovaAI"
    assert len(snap.items) == 2

    fast = snap.items[0]
    assert fast.name == "Nova-Fast"
    comps = {c.name: c for c in fast.components}
    assert comps["input_tokens"].amount == pytest.approx(0.40)
    assert comps["input_tokens"].unit == "1m_tokens"
    assert comps["output_tokens"].amount == pytest.approx(1.60)
    assert fast.quotas["context_window"].limit == pytest.approx(128_000.0)


def test_extract_saas_comparison_matrix_from_html() -> None:
    html = """
    <table>
      <tr><th>Feature</th><th>Starter</th><th>Pro</th></tr>
      <tr><td>Price</td><td>$19/mo</td><td>$79/mo</td></tr>
      <tr><td>Seats</td><td>5</td><td>25</td></tr>
      <tr><td>SSO</td><td>✗</td><td>✓</td></tr>
      <tr><td>Audit Logs</td><td>No</td><td>Yes</td></tr>
    </table>
    """
    snap = extract_snapshot_from_html(html, provider="MetricBox", category="saas")
    assert len(snap.items) == 2
    starter, pro = snap.items
    assert starter.components[0].amount == pytest.approx(19.0)
    assert pro.components[0].amount == pytest.approx(79.0)
    assert pro.quotas["seats"].limit == pytest.approx(25.0)
    assert "SSO" in pro.features
    assert "SSO" not in starter.features


def test_extract_pricing_cards_from_html() -> None:
    html = """
    <div class="pricing-card">
      <h3>Team</h3>
      <span class="price">$15/user/mo</span>
      <ul>
        <li>100 GB storage</li>
        <li>Unlimited projects</li>
        <li>SAML SSO</li>
      </ul>
    </div>
    """
    snap = extract_snapshot_from_html(html, provider="CardSaaS")
    assert len(snap.items) == 1
    team = snap.items[0]
    assert team.name == "Team"
    assert team.components[0].unit == "seat_month"
    assert team.quotas["storage"].limit == pytest.approx(100.0)
    assert team.quotas["projects"].limit is None
    assert "SAML SSO" in team.features


def test_malformed_inputs_raise_parse_error(tmp_path: Path) -> None:
    bad_json = tmp_path / "broken.json"
    bad_json.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ParseError):
        load_snapshot(bad_json)

    empty_html = tmp_path / "empty.html"
    empty_html.write_text("<html><body><p>Nothing here</p></body></html>", encoding="utf-8")
    with pytest.raises(ParseError):
        load_snapshot(empty_html)

    missing_provider = tmp_path / "no_provider.json"
    missing_provider.write_text('{"items": []}', encoding="utf-8")
    with pytest.raises(ParseError):
        load_snapshot(missing_provider)

    with pytest.raises(ParseError):
        load_workload(tmp_path / "does_not_exist.yaml")
