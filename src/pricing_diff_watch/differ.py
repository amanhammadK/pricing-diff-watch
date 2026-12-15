"""Snapshot diff engine for detecting price hikes, shrinkflation, and tier renames."""

from __future__ import annotations

import math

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
)
from pricing_diff_watch.normalizer import evaluate_tiered_cost, normalize_snapshot


def _pct_change(before: float, after: float) -> float | None:
    if abs(before) < 1e-12:
        return None if abs(after) < 1e-12 else 100.0
    return ((after - before) / before) * 100.0


def _hike_severity(pct: float | None) -> ChangeSeverity:
    if pct is None:
        return ChangeSeverity.HIGH
    if pct >= 25.0:
        return ChangeSeverity.CRITICAL
    if pct >= 10.0:
        return ChangeSeverity.HIGH
    if pct >= 3.0:
        return ChangeSeverity.MEDIUM
    return ChangeSeverity.LOW


def _shrink_severity(before: float | None, after: float | None) -> ChangeSeverity:
    if before is None and after is not None:
        # Unlimited -> hard cap
        return ChangeSeverity.CRITICAL
    if before is not None and after is not None and before > 0:
        drop_pct = ((before - after) / before) * 100.0
        if drop_pct >= 40.0:
            return ChangeSeverity.CRITICAL
        if drop_pct >= 20.0:
            return ChangeSeverity.HIGH
        return ChangeSeverity.MEDIUM
    return ChangeSeverity.HIGH


def _primary_price(item: PricingItem) -> float | None:
    """Return a representative monthly/unit price for similarity matching."""
    if not item.components:
        return None
    for preferred in ("base", "seat", "input_tokens", "compute_hours"):
        for comp in item.components:
            if comp.name == preferred:
                return comp.amount
    return item.components[0].amount


def _item_similarity(a: PricingItem, b: PricingItem) -> float:
    """Compute structural similarity [0.0, 1.0] to detect renamed tiers."""
    if a.category != b.category:
        return 0.0

    signals: list[tuple[float, float]] = []  # (score, weight)

    # 1. Feature set Jaccard similarity
    feats_a = {f.strip().lower() for f in a.features if f.strip()}
    feats_b = {f.strip().lower() for f in b.features if f.strip()}
    if feats_a or feats_b:
        union = feats_a | feats_b
        jaccard = len(feats_a & feats_b) / len(union) if union else 0.0
        signals.append((jaccard, 0.40))

    # 2. Quota key & magnitude similarity
    q_keys_a = set(a.quotas.keys())
    q_keys_b = set(b.quotas.keys())
    if q_keys_a or q_keys_b:
        shared = q_keys_a & q_keys_b
        key_overlap = len(shared) / len(q_keys_a | q_keys_b)
        value_scores: list[float] = []
        for k in shared:
            la, lb = a.quotas[k].limit, b.quotas[k].limit
            if la is None and lb is None:
                value_scores.append(1.0)
            elif la is None or lb is None:
                value_scores.append(0.3)
            elif max(la, lb) == 0:
                value_scores.append(1.0)
            else:
                value_scores.append(min(la, lb) / max(la, lb))
        val_sim = sum(value_scores) / len(value_scores) if value_scores else 0.0
        signals.append((0.6 * key_overlap + 0.4 * val_sim, 0.30))

    # 3. Component structure & price proximity
    comp_keys_a = {(c.name, c.unit) for c in a.components}
    comp_keys_b = {(c.name, c.unit) for c in b.components}
    if comp_keys_a or comp_keys_b:
        comp_overlap = len(comp_keys_a & comp_keys_b) / len(comp_keys_a | comp_keys_b)
        pa, pb = _primary_price(a), _primary_price(b)
        if pa is not None and pb is not None and max(pa, pb) > 0:
            ratio = min(pa, pb) / max(pa, pb)
            # Even a 2x price hike still has 0.5 price ratio
            price_sim = ratio
        elif pa == pb:
            price_sim = 1.0
        else:
            price_sim = 0.0
        signals.append((0.5 * comp_overlap + 0.5 * price_sim, 0.30))

    if not signals:
        return 0.0
    total_weight = sum(w for _, w in signals)
    return sum(s * w for s, w in signals) / total_weight


def match_items(
    before_items: tuple[PricingItem, ...],
    after_items: tuple[PricingItem, ...],
    rename_threshold: float = 0.50,
) -> tuple[
    list[tuple[PricingItem, PricingItem, RenamedTier | None]],
    list[PricingItem],
    list[PricingItem],
]:
    """Match items across snapshots, detecting renamed tiers via structural similarity."""
    matched: list[tuple[PricingItem, PricingItem, RenamedTier | None]] = []
    before_unmatched = list(before_items)
    after_unmatched = list(after_items)

    # Pass 1: exact ID match
    after_by_id = {item.id: item for item in after_unmatched}
    still_before: list[PricingItem] = []
    matched_after_ids: set[str] = set()
    for b_item in before_unmatched:
        if b_item.id in after_by_id and b_item.id not in matched_after_ids:
            a_item = after_by_id[b_item.id]
            rename_info = None
            if b_item.name.strip().lower() != a_item.name.strip().lower():
                rename_info = RenamedTier(
                    before_id=b_item.id,
                    before_name=b_item.name,
                    after_id=a_item.id,
                    after_name=a_item.name,
                    similarity=1.0,
                )
            matched.append((b_item, a_item, rename_info))
            matched_after_ids.add(a_item.id)
        else:
            still_before.append(b_item)
    before_unmatched = still_before
    after_unmatched = [i for i in after_unmatched if i.id not in matched_after_ids]

    # Pass 2: exact normalized name match (ID changed, name stayed same)
    after_by_name = {item.name.strip().lower(): item for item in after_unmatched}
    still_before = []
    matched_after_ids = set()
    for b_item in before_unmatched:
        key = b_item.name.strip().lower()
        if key in after_by_name and after_by_name[key].id not in matched_after_ids:
            a_item = after_by_name[key]
            matched.append((b_item, a_item, None))
            matched_after_ids.add(a_item.id)
        else:
            still_before.append(b_item)
    before_unmatched = still_before
    after_unmatched = [i for i in after_unmatched if i.id not in matched_after_ids]

    # Pass 3: structural similarity pairing for renamed tiers
    if before_unmatched and after_unmatched:
        candidates: list[tuple[float, int, int]] = []
        for bi, b_item in enumerate(before_unmatched):
            for ai, a_item in enumerate(after_unmatched):
                score = _item_similarity(b_item, a_item)
                if score >= rename_threshold:
                    candidates.append((score, bi, ai))
        candidates.sort(key=lambda x: x[0], reverse=True)

        used_b: set[int] = set()
        used_a: set[int] = set()
        for score, bi, ai in candidates:
            if bi in used_b or ai in used_a:
                continue
            used_b.add(bi)
            used_a.add(ai)
            b_item = before_unmatched[bi]
            a_item = after_unmatched[ai]
            rename_info = RenamedTier(
                before_id=b_item.id,
                before_name=b_item.name,
                after_id=a_item.id,
                after_name=a_item.name,
                similarity=score,
            )
            matched.append((b_item, a_item, rename_info))

        before_unmatched = [item for idx, item in enumerate(before_unmatched) if idx not in used_b]
        after_unmatched = [item for idx, item in enumerate(after_unmatched) if idx not in used_a]

    return matched, before_unmatched, after_unmatched


def _diff_tiered_components(
    item: PricingItem,
    before_c: PriceComponent,
    after_c: PriceComponent,
    tolerance: float,
) -> list[DiffFinding]:
    """Compare graduated usage tiers across boundary volumes."""
    findings: list[DiffFinding] = []
    # Collect probe volumes from tier bounds plus a high-volume probe
    bounds = sorted(
        {t.up_to for t in (*before_c.tiers, *after_c.tiers) if t.up_to is not None and t.up_to > 0}
    )
    probes: list[float] = []
    for b in bounds:
        probes.append(b)
        probes.append(b * 1.5)
    if not probes:
        probes = [1.0, 10.0, 100.0]

    max_increase_pct: float | None = None
    max_increase_probe: tuple[float, float, float] | None = None
    max_decrease_pct: float | None = None
    max_decrease_probe: tuple[float, float, float] | None = None

    for vol in probes:
        cost_before = (
            evaluate_tiered_cost(before_c.tiers, vol) if before_c.tiers else before_c.amount * vol
        )
        cost_after = (
            evaluate_tiered_cost(after_c.tiers, vol) if after_c.tiers else after_c.amount * vol
        )
        if abs(cost_after - cost_before) <= tolerance:
            continue
        pct = _pct_change(cost_before, cost_after)
        if cost_after > cost_before:
            if pct is not None and (max_increase_pct is None or pct > max_increase_pct):
                max_increase_pct = pct
                max_increase_probe = (vol, cost_before, cost_after)
        else:
            if pct is not None and (max_decrease_pct is None or pct < max_decrease_pct):
                max_decrease_pct = pct
                max_decrease_probe = (vol, cost_before, cost_after)

    before_bounds = [t.up_to for t in before_c.tiers]
    after_bounds = [t.up_to for t in after_c.tiers]
    if before_bounds != after_bounds:
        findings.append(
            DiffFinding(
                kind=ChangeKind.TIER_RESTRUCTURED,
                severity=ChangeSeverity.MEDIUM,
                item_id=item.id,
                item_name=item.name,
                field=f"component:{after_c.name}.tiers",
                before=[t.to_dict() for t in before_c.tiers],
                after=[t.to_dict() for t in after_c.tiers],
                message=(
                    f"{item.name} ({after_c.name}): usage tier brackets restructured "
                    f"({before_bounds} -> {after_bounds})."
                ),
            )
        )

    if max_increase_probe is not None:
        vol, cb, ca = max_increase_probe
        pct = _pct_change(cb, ca)
        findings.append(
            DiffFinding(
                kind=ChangeKind.PRICE_INCREASE,
                severity=_hike_severity(pct),
                item_id=item.id,
                item_name=item.name,
                field=f"component:{after_c.name}@{vol:g}_{after_c.unit}",
                before=round(cb, 4),
                after=round(ca, 4),
                delta=round(ca - cb, 4),
                pct_change=round(pct, 2) if pct is not None else None,
                is_effective_hike=True,
                message=(
                    f"{item.name} ({after_c.name}): tiered cost at {vol:g} {after_c.unit} "
                    f"rose from {cb:.4f} to {ca:.4f} {after_c.currency} "
                    f"({pct:+.1f}%)."
                    if pct is not None
                    else f"{item.name} ({after_c.name}): tiered cost increased."
                ),
            )
        )
    elif max_decrease_probe is not None:
        vol, cb, ca = max_decrease_probe
        pct = _pct_change(cb, ca)
        findings.append(
            DiffFinding(
                kind=ChangeKind.PRICE_DECREASE,
                severity=ChangeSeverity.INFO,
                item_id=item.id,
                item_name=item.name,
                field=f"component:{after_c.name}@{vol:g}_{after_c.unit}",
                before=round(cb, 4),
                after=round(ca, 4),
                delta=round(ca - cb, 4),
                pct_change=round(pct, 2) if pct is not None else None,
                message=(
                    f"{item.name} ({after_c.name}): tiered cost at {vol:g} {after_c.unit} "
                    f"dropped from {cb:.4f} to {ca:.4f} {after_c.currency} ({pct:+.1f}%)."
                    if pct is not None
                    else f"{item.name} ({after_c.name}): tiered cost decreased."
                ),
            )
        )
    return findings


def _diff_components(
    before_item: PricingItem,
    after_item: PricingItem,
    tolerance: float,
) -> tuple[list[DiffFinding], bool]:
    """Diff all price components on a matched item. Returns (findings, price_dropped)."""
    findings: list[DiffFinding] = []
    price_dropped = False

    before_map: dict[tuple[str, str], PriceComponent] = {
        (c.name, c.unit): c for c in before_item.components
    }
    after_map: dict[tuple[str, str], PriceComponent] = {
        (c.name, c.unit): c for c in after_item.components
    }

    # Secondary lookup by component name when unit family shifted (e.g., month -> seat_month)
    before_by_name = {c.name: c for c in before_item.components}
    after_by_name = {c.name: c for c in after_item.components}

    handled_after: set[tuple[str, str]] = set()

    for key, bc in before_map.items():
        ac = after_map.get(key)
        if ac is None and bc.name in after_by_name:
            candidate = after_by_name[bc.name]
            if (candidate.name, candidate.unit) not in before_map:
                ac = candidate
                handled_after.add((ac.name, ac.unit))
                findings.append(
                    DiffFinding(
                        kind=ChangeKind.BILLING_SHIFT,
                        severity=ChangeSeverity.HIGH,
                        item_id=after_item.id,
                        item_name=after_item.name,
                        field=f"component:{ac.name}.unit",
                        before=f"{bc.amount:g} {bc.currency}/{bc.unit}",
                        after=f"{ac.amount:g} {ac.currency}/{ac.unit}",
                        is_effective_hike=(bc.unit == "month" and ac.unit == "seat_month"),
                        message=(
                            f"{after_item.name} ({ac.name}): pricing unit shifted from "
                            f"{bc.unit} to {ac.unit} "
                            f"({bc.amount:g} -> {ac.amount:g} {ac.currency})."
                        ),
                    )
                )
                continue

        if ac is None:
            findings.append(
                DiffFinding(
                    kind=ChangeKind.PRICE_DECREASE if bc.amount > 0 else ChangeKind.ITEM_REMOVED,
                    severity=ChangeSeverity.INFO,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"component:{bc.name}",
                    before=bc.amount,
                    after=None,
                    delta=-bc.amount,
                    message=(
                        f"{after_item.name}: component '{bc.name}' "
                        f"({bc.amount:g} {bc.currency}/{bc.unit}) removed."
                    ),
                )
            )
            if bc.amount > 0:
                price_dropped = True
            continue

        handled_after.add((ac.name, ac.unit))

        if bc.billing_period != ac.billing_period:
            findings.append(
                DiffFinding(
                    kind=ChangeKind.BILLING_SHIFT,
                    severity=ChangeSeverity.MEDIUM,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"component:{ac.name}.billing_period",
                    before=bc.billing_period,
                    after=ac.billing_period,
                    message=(
                        f"{after_item.name} ({ac.name}): billing period changed "
                        f"from {bc.billing_period} to {ac.billing_period}."
                    ),
                )
            )

        if bc.tiers or ac.tiers:
            tier_findings = _diff_tiered_components(after_item, bc, ac, tolerance)
            findings.extend(tier_findings)
            if any(f.kind == ChangeKind.PRICE_DECREASE for f in tier_findings):
                price_dropped = True
            continue

        delta = ac.amount - bc.amount
        if abs(delta) <= tolerance:
            continue

        pct = _pct_change(bc.amount, ac.amount)
        if delta > 0:
            findings.append(
                DiffFinding(
                    kind=ChangeKind.PRICE_INCREASE,
                    severity=_hike_severity(pct),
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"component:{ac.name}",
                    before=round(bc.amount, 6),
                    after=round(ac.amount, 6),
                    delta=round(delta, 6),
                    pct_change=round(pct, 2) if pct is not None else None,
                    is_effective_hike=True,
                    message=(
                        f"{after_item.name} ({ac.name}): normalized rate rose from "
                        f"{bc.amount:g} to {ac.amount:g} {ac.currency}/{ac.unit} "
                        f"({pct:+.1f}%)."
                        if pct is not None
                        else f"{after_item.name} ({ac.name}): rate increased from "
                        f"{bc.amount:g} to {ac.amount:g} {ac.currency}/{ac.unit}."
                    ),
                )
            )
        else:
            price_dropped = True
            findings.append(
                DiffFinding(
                    kind=ChangeKind.PRICE_DECREASE,
                    severity=ChangeSeverity.INFO,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"component:{ac.name}",
                    before=round(bc.amount, 6),
                    after=round(ac.amount, 6),
                    delta=round(delta, 6),
                    pct_change=round(pct, 2) if pct is not None else None,
                    message=(
                        f"{after_item.name} ({ac.name}): normalized rate decreased from "
                        f"{bc.amount:g} to {ac.amount:g} {ac.currency}/{ac.unit} ({pct:+.1f}%)."
                        if pct is not None
                        else f"{after_item.name} ({ac.name}): rate decreased."
                    ),
                )
            )

    # New paid components introduced on an existing plan
    for key, ac in after_map.items():
        if key in handled_after or ac.name in before_by_name:
            continue
        if ac.amount > tolerance or ac.tiers:
            findings.append(
                DiffFinding(
                    kind=ChangeKind.PRICE_INCREASE,
                    severity=ChangeSeverity.HIGH,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"component:{ac.name}",
                    before=0.0,
                    after=round(ac.amount, 6),
                    delta=round(ac.amount, 6),
                    pct_change=100.0,
                    is_effective_hike=True,
                    message=(
                        f"{after_item.name}: new billable component '{ac.name}' added at "
                        f"{ac.amount:g} {ac.currency}/{ac.unit}."
                    ),
                )
            )

    return findings, price_dropped


def _diff_quotas(
    before_item: PricingItem,
    after_item: PricingItem,
    price_dropped: bool,
) -> list[DiffFinding]:
    """Compare quotas to flag shrinkflation (lower limits or newly introduced caps)."""
    findings: list[DiffFinding] = []
    all_metrics = sorted(set(before_item.quotas.keys()) | set(after_item.quotas.keys()))

    for metric in all_metrics:
        bq: Quota | None = before_item.quotas.get(metric)
        aq: Quota | None = after_item.quotas.get(metric)

        if bq is not None and aq is None:
            unit_sfx = f" {bq.unit}" if bq.unit else ""
            findings.append(
                DiffFinding(
                    kind=ChangeKind.QUOTA_SHRINKAGE,
                    severity=ChangeSeverity.HIGH,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"quota:{metric}",
                    before=bq.limit if bq.limit is not None else "unlimited",
                    after=None,
                    is_shrinkflation=True,
                    is_effective_hike=not price_dropped,
                    message=(
                        f"{after_item.name}: quota '{metric}' "
                        f"({bq.limit if bq.limit is not None else 'unlimited'}{unit_sfx}) "
                        f"was removed from plan."
                    ),
                )
            )
            continue

        if bq is None and aq is not None:
            unit_sfx = f" {aq.unit}" if aq.unit else ""
            findings.append(
                DiffFinding(
                    kind=ChangeKind.QUOTA_EXPANSION,
                    severity=ChangeSeverity.INFO,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"quota:{metric}",
                    before=None,
                    after=aq.limit if aq.limit is not None else "unlimited",
                    message=(
                        f"{after_item.name}: quota '{metric}' added "
                        f"({aq.limit if aq.limit is not None else 'unlimited'}{unit_sfx})."
                    ),
                )
            )
            continue

        assert bq is not None and aq is not None
        if bq.limit == aq.limit:
            continue

        unit_sfx = f" {aq.unit}" if aq.unit else ""

        # Unlimited -> Capped
        if bq.limit is None and aq.limit is not None:
            findings.append(
                DiffFinding(
                    kind=ChangeKind.QUOTA_SHRINKAGE,
                    severity=ChangeSeverity.CRITICAL,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"quota:{metric}",
                    before="unlimited",
                    after=aq.limit,
                    is_shrinkflation=True,
                    is_effective_hike=not price_dropped,
                    message=(
                        f"{after_item.name}: shrinkflation detected - '{metric}' changed from "
                        f"unlimited to capped at {aq.limit:g}{unit_sfx}."
                    ),
                )
            )
        # Capped -> Unlimited
        elif bq.limit is not None and aq.limit is None:
            b_unit_sfx = f" {bq.unit}" if bq.unit else ""
            findings.append(
                DiffFinding(
                    kind=ChangeKind.QUOTA_EXPANSION,
                    severity=ChangeSeverity.INFO,
                    item_id=after_item.id,
                    item_name=after_item.name,
                    field=f"quota:{metric}",
                    before=bq.limit,
                    after="unlimited",
                    message=(
                        f"{after_item.name}: quota '{metric}' expanded from "
                        f"{bq.limit:g}{b_unit_sfx} to unlimited."
                    ),
                )
            )
        elif bq.limit is not None and aq.limit is not None:
            delta = aq.limit - bq.limit
            if math.isclose(delta, 0.0, abs_tol=1e-9):
                continue
            pct = _pct_change(bq.limit, aq.limit)
            if delta < 0:
                effective_note = ""
                if not price_dropped and aq.limit > 0:
                    eff_hike = ((bq.limit / aq.limit) - 1.0) * 100.0
                    effective_note = f" (effective unit cost +{eff_hike:.1f}%)"
                findings.append(
                    DiffFinding(
                        kind=ChangeKind.QUOTA_SHRINKAGE,
                        severity=_shrink_severity(bq.limit, aq.limit),
                        item_id=after_item.id,
                        item_name=after_item.name,
                        field=f"quota:{metric}",
                        before=bq.limit,
                        after=aq.limit,
                        delta=round(delta, 6),
                        pct_change=round(pct, 2) if pct is not None else None,
                        is_shrinkflation=True,
                        is_effective_hike=not price_dropped,
                        message=(
                            f"{after_item.name}: shrinkflation on '{metric}' "
                            f"({bq.limit:g} -> {aq.limit:g}{unit_sfx}, {pct:+.1f}%)"
                            f"{effective_note}."
                            if pct is not None
                            else f"{after_item.name}: quota '{metric}' reduced."
                        ),
                    )
                )
            else:
                findings.append(
                    DiffFinding(
                        kind=ChangeKind.QUOTA_EXPANSION,
                        severity=ChangeSeverity.INFO,
                        item_id=after_item.id,
                        item_name=after_item.name,
                        field=f"quota:{metric}",
                        before=bq.limit,
                        after=aq.limit,
                        delta=round(delta, 6),
                        pct_change=round(pct, 2) if pct is not None else None,
                        message=(
                            f"{after_item.name}: quota '{metric}' expanded "
                            f"({bq.limit:g} -> {aq.limit:g}{unit_sfx}, {pct:+.1f}%)."
                            if pct is not None
                            else f"{after_item.name}: quota '{metric}' expanded."
                        ),
                    )
                )

    return findings


def _diff_features(
    before_item: PricingItem,
    after_item: PricingItem,
    price_dropped: bool,
) -> list[DiffFinding]:
    """Compare included feature lists case-insensitively."""
    findings: list[DiffFinding] = []
    before_map = {f.strip().lower(): f.strip() for f in before_item.features if f.strip()}
    after_map = {f.strip().lower(): f.strip() for f in after_item.features if f.strip()}

    for key in sorted(before_map.keys() - after_map.keys()):
        feat = before_map[key]
        findings.append(
            DiffFinding(
                kind=ChangeKind.FEATURE_REMOVED,
                severity=ChangeSeverity.MEDIUM,
                item_id=after_item.id,
                item_name=after_item.name,
                field="features",
                before=feat,
                after=None,
                is_shrinkflation=not price_dropped,
                message=f"{after_item.name}: feature removed - '{feat}'.",
            )
        )

    for key in sorted(after_map.keys() - before_map.keys()):
        feat = after_map[key]
        findings.append(
            DiffFinding(
                kind=ChangeKind.FEATURE_ADDED,
                severity=ChangeSeverity.INFO,
                item_id=after_item.id,
                item_name=after_item.name,
                field="features",
                before=None,
                after=feat,
                message=f"{after_item.name}: feature added - '{feat}'.",
            )
        )

    return findings


def diff_snapshots(
    before: PricingSnapshot,
    after: PricingSnapshot,
    rename_threshold: float = 0.50,
    price_tolerance: float = 1e-6,
) -> SnapshotDiff:
    """Compare two pricing snapshots after canonical unit normalization."""
    norm_before = normalize_snapshot(before)
    norm_after = normalize_snapshot(after)

    matched, removed_items, added_items = match_items(
        norm_before.items,
        norm_after.items,
        rename_threshold=rename_threshold,
    )

    findings: list[DiffFinding] = []
    renamed_tiers: list[RenamedTier] = []

    for b_item, a_item, rename_info in matched:
        if rename_info is not None:
            renamed_tiers.append(rename_info)
            findings.append(
                DiffFinding(
                    kind=ChangeKind.TIER_RENAMED,
                    severity=ChangeSeverity.MEDIUM,
                    item_id=a_item.id,
                    item_name=a_item.name,
                    field="name",
                    before=b_item.name,
                    after=a_item.name,
                    message=(
                        f"Tier renamed: '{b_item.name}' -> '{a_item.name}' "
                        f"(structural similarity {rename_info.similarity:.0%})."
                    ),
                )
            )

        comp_findings, price_dropped = _diff_components(b_item, a_item, price_tolerance)
        findings.extend(comp_findings)
        findings.extend(_diff_quotas(b_item, a_item, price_dropped))
        findings.extend(_diff_features(b_item, a_item, price_dropped))

    for r_item in removed_items:
        findings.append(
            DiffFinding(
                kind=ChangeKind.ITEM_REMOVED,
                severity=ChangeSeverity.HIGH,
                item_id=r_item.id,
                item_name=r_item.name,
                field="item",
                before=r_item.name,
                after=None,
                message=f"Plan/SKU removed: '{r_item.name}' ({r_item.id}).",
            )
        )

    for a_item in added_items:
        findings.append(
            DiffFinding(
                kind=ChangeKind.ITEM_ADDED,
                severity=ChangeSeverity.INFO,
                item_id=a_item.id,
                item_name=a_item.name,
                field="item",
                before=None,
                after=a_item.name,
                message=f"Plan/SKU added: '{a_item.name}' ({a_item.id}).",
            )
        )

    # Sort findings by severity (most critical first), then item_name
    severity_rank: dict[ChangeSeverity, int] = {
        ChangeSeverity.CRITICAL: 0,
        ChangeSeverity.HIGH: 1,
        ChangeSeverity.MEDIUM: 2,
        ChangeSeverity.LOW: 3,
        ChangeSeverity.INFO: 4,
    }
    findings.sort(key=lambda f: (severity_rank[f.severity], f.item_name.lower(), f.field))

    provider = norm_after.provider or norm_before.provider
    return SnapshotDiff(
        provider=provider,
        before_captured_at=norm_before.captured_at,
        after_captured_at=norm_after.captured_at,
        findings=tuple(findings),
        renamed_tiers=tuple(renamed_tiers),
    )


def exceeds_hike_threshold(
    diff: SnapshotDiff,
    threshold_pct: float = 0.0,
    include_shrinkflation: bool = False,
) -> bool:
    """Return True if any price increase exceeds threshold_pct (or shrinkflation is present)."""
    for finding in diff.findings:
        if finding.kind == ChangeKind.PRICE_INCREASE:
            pct = finding.pct_change if finding.pct_change is not None else 100.0
            if pct > threshold_pct:
                return True
        if include_shrinkflation and (
            finding.kind == ChangeKind.QUOTA_SHRINKAGE or finding.is_shrinkflation
        ):
            return True
    return False
