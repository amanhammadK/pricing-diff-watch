"""Parsers for JSON, YAML (stdlib-only), and HTML pricing tables/cards."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from pricing_diff_watch.models import (
    PriceComponent,
    PricingItem,
    PricingSnapshot,
    Quota,
    UsageTier,
    WorkloadProfile,
)


class ParseError(ValueError):
    """Raised when a snapshot, YAML document, HTML page, or workload file is invalid."""


# ---------------------------------------------------------------------------
# Pure-stdlib YAML subset parser
# ---------------------------------------------------------------------------


def _strip_yaml_comment(line: str) -> str:
    """Remove trailing unquoted `# comment` from a YAML line."""
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _split_top_level(text: str, delimiter: str = ",") -> list[str]:
    """Split flow collections by delimiter while respecting quotes and nesting."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False

    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
                buf.append(ch)
            elif ch in "]}":
                depth -= 1
                buf.append(ch)
            elif ch == delimiter and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _parse_yaml_scalar(raw: str) -> Any:
    """Convert a YAML scalar or inline flow collection to a Python value."""
    val = raw.strip()
    if not val or val in {"null", "Null", "NULL", "~"}:
        return None
    if val in {"true", "True", "TRUE"}:
        return True
    if val in {"false", "False", "FALSE"}:
        return False

    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        if val.startswith('"'):
            try:
                return json.loads(val)
            except json.JSONDecodeError:
                return val[1:-1]
        return val[1:-1].replace("''", "'")

    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_yaml_scalar(item) for item in _split_top_level(inner, ",")]

    if val.startswith("{") and val.endswith("}"):
        inner = val[1:-1].strip()
        if not inner:
            return {}
        result: dict[str, Any] = {}
        for entry in _split_top_level(inner, ","):
            key, sep, entry_val = _split_mapping_entry(entry)
            if not sep:
                raise ParseError(f"Invalid inline YAML mapping entry: {entry!r}")
            result[str(_parse_yaml_scalar(key))] = _parse_yaml_scalar(entry_val)
        return result

    # Numeric detection (integers & floats, supporting underscores like 1_000_000)
    compact = val.replace("_", "")
    if re.fullmatch(r"[+-]?\d+", compact):
        return int(compact)
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?", compact) or re.fullmatch(
        r"[+-]?\d+[eE][+-]?\d+", compact
    ):
        return float(compact)

    return val


def _split_mapping_entry(content: str) -> tuple[str, bool, str]:
    """Split `key: value` outside quotes/brackets; returns (key, found_colon, value)."""
    in_single = False
    in_double = False
    depth = 0
    for idx, ch in enumerate(content):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
            elif ch == ":" and depth == 0:
                next_ch = content[idx + 1] if idx + 1 < len(content) else ""
                if next_ch == "" or next_ch.isspace():
                    return content[:idx].strip(), True, content[idx + 1 :].strip()
    return content, False, ""


def parse_yaml(text: str) -> Any:
    """Parse a standard YAML document (mappings, sequences, scalars) using stdlib only."""
    lines: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        cleaned = _strip_yaml_comment(raw_line)
        if not cleaned.strip():
            continue
        if cleaned.strip() in {"---", "..."}:
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        if "\t" in cleaned[:indent]:
            raise ParseError("Tabs are not permitted for YAML indentation.")
        lines.append((indent, cleaned.lstrip(" ")))

    if not lines:
        return {}

    def parse_block(index: int, expected_indent: int) -> tuple[Any, int]:
        if index >= len(lines):
            return None, index

        indent, content = lines[index]
        if indent < expected_indent:
            return None, index

        if content.startswith("- ") or content == "-":
            return parse_sequence(index, indent)

        _, is_map, _ = _split_mapping_entry(content)
        if is_map:
            return parse_mapping(index, indent)

        return _parse_yaml_scalar(content), index + 1

    def parse_sequence(index: int, seq_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        while index < len(lines):
            indent, content = lines[index]
            if indent < seq_indent:
                break
            if indent > seq_indent:
                raise ParseError(f"Unexpected indentation in YAML sequence near: {content!r}")
            if not (content.startswith("- ") or content == "-"):
                break

            rest = content[2:].strip() if content.startswith("- ") else ""
            if not rest:
                index += 1
                if index < len(lines) and lines[index][0] > seq_indent:
                    item, index = parse_block(index, lines[index][0])
                    items.append(item)
                else:
                    items.append(None)
                continue

            # Inline mapping started on same line as `- `, e.g. `- name: Pro`
            key, is_map, val_str = _split_mapping_entry(rest)
            if is_map and not rest.startswith("{") and not rest.startswith("["):
                entry: dict[str, Any] = {}
                key_name = str(_parse_yaml_scalar(key))
                item_indent = seq_indent + 2
                if val_str:
                    entry[key_name] = _parse_yaml_scalar(val_str)
                    index += 1
                else:
                    index += 1
                    if index < len(lines) and lines[index][0] > item_indent:
                        entry[key_name], index = parse_block(index, lines[index][0])
                    elif (
                        index < len(lines)
                        and lines[index][0] == item_indent
                        and (lines[index][1].startswith("- ") or lines[index][1] == "-")
                    ):
                        entry[key_name], index = parse_sequence(index, item_indent)
                    else:
                        entry[key_name] = None

                # Consume sibling keys belonging to this list-item mapping
                while index < len(lines) and lines[index][0] >= item_indent:
                    sub_indent, sub_content = lines[index]
                    if sub_indent > item_indent:
                        raise ParseError(
                            f"Unexpected indentation inside YAML sequence item: {sub_content!r}"
                        )
                    sub_key, sub_is_map, sub_val = _split_mapping_entry(sub_content)
                    if not sub_is_map:
                        break
                    sk_name = str(_parse_yaml_scalar(sub_key))
                    if sub_val:
                        entry[sk_name] = _parse_yaml_scalar(sub_val)
                        index += 1
                    else:
                        index += 1
                        if index < len(lines) and lines[index][0] > item_indent:
                            entry[sk_name], index = parse_block(index, lines[index][0])
                        elif (
                            index < len(lines)
                            and lines[index][0] == item_indent
                            and (lines[index][1].startswith("- ") or lines[index][1] == "-")
                        ):
                            entry[sk_name], index = parse_sequence(index, item_indent)
                        else:
                            entry[sk_name] = None
                items.append(entry)
            else:
                items.append(_parse_yaml_scalar(rest))
                index += 1

        return items, index

    def parse_mapping(index: int, map_indent: int) -> tuple[dict[str, Any], int]:
        mapping: dict[str, Any] = {}
        while index < len(lines):
            indent, content = lines[index]
            if indent < map_indent:
                break
            if indent > map_indent:
                raise ParseError(f"Unexpected indentation in YAML mapping near: {content!r}")
            if content.startswith("- ") or content == "-":
                break

            key, is_map, val_str = _split_mapping_entry(content)
            if not is_map:
                raise ParseError(f"Expected YAML key-value pair, got: {content!r}")
            key_name = str(_parse_yaml_scalar(key))

            if val_str:
                mapping[key_name] = _parse_yaml_scalar(val_str)
                index += 1
            else:
                index += 1
                if index < len(lines) and lines[index][0] > map_indent:
                    mapping[key_name], index = parse_block(index, lines[index][0])
                elif (
                    index < len(lines)
                    and lines[index][0] == map_indent
                    and (lines[index][1].startswith("- ") or lines[index][1] == "-")
                ):
                    mapping[key_name], index = parse_sequence(index, map_indent)
                else:
                    mapping[key_name] = None

        return mapping, index

    parsed, _ = parse_block(0, lines[0][0])
    return parsed


# ---------------------------------------------------------------------------
# Price and quota string parsing (used by HTML extractor & shorthand fields)
# ---------------------------------------------------------------------------

_CURRENCY_SYMBOLS = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
}

_PRICE_RE = re.compile(
    r"(?P<sym>[$€£¥])?\s*"
    r"(?P<amount>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"\s*(?P<code_after>USD|EUR|GBP|JPY)?\s*"
    r"(?:(?:/|per)\s*(?P<unit>[A-Za-z0-9_.\s/-]{1,36}))?",
    re.IGNORECASE,
)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "item"


def parse_price_expression(
    text: str,
    default_currency: str = "USD",
    default_unit: str = "month",
    default_name: str = "base",
) -> PriceComponent | None:
    """Parse a human-readable price string such as `$29/seat/mo` or `$2.50 / 1M tokens`."""
    cleaned = " ".join(text.strip().split())
    lower = cleaned.lower()

    if not cleaned or any(
        tok in lower for tok in ("contact sales", "custom pricing", "talk to us")
    ):
        return None
    if re.fullmatch(r"free(?:\s+forever)?|\$0(?:\.00)?(?:/\w+)?", lower):
        return PriceComponent(
            name=default_name,
            amount=0.0,
            unit=default_unit,
            currency=default_currency,
            billing_period="monthly" if "month" in default_unit else "usage",
        )

    match = _PRICE_RE.search(cleaned)
    if not match:
        return None

    # Avoid misinterpreting plain counts like "100 GB" or "128K context" as money
    # unless a currency symbol/code is present or default_unit implies a price cell.
    sym = match.group("sym")
    code_after = match.group("code_after")
    if not sym and not code_after and not re.search(r"(usd|eur|gbp|\$|€|£)", lower):
        # Allow pure decimal price only if string is just a number (e.g. inside a "$ / 1M" column)
        if not re.fullmatch(r"\d+(?:\.\d+)?", cleaned):
            return None

    currency = _CURRENCY_SYMBOLS.get(sym or "", (code_after or default_currency).upper())
    amount = float(match.group("amount").replace(",", ""))
    raw_unit_frag = (match.group("unit") or "").strip().lower()

    unit = default_unit
    billing_period = "monthly"

    if raw_unit_frag:
        if (
            any(k in raw_unit_frag for k in ("1m", "million", "1,000,000"))
            and "tok" in raw_unit_frag
        ):
            unit = "1m_tokens"
            billing_period = "usage"
        elif (
            any(k in raw_unit_frag for k in ("1k", "1,000", "thousand")) and "tok" in raw_unit_frag
        ):
            unit = "1k_tokens"
            billing_period = "usage"
        elif "tok" in raw_unit_frag:
            unit = "1m_tokens" if "m" in raw_unit_frag else "1k_tokens"
            billing_period = "usage"
        elif any(k in raw_unit_frag for k in ("1m", "million")) and any(
            r in raw_unit_frag for r in ("req", "call")
        ):
            unit = "1m_requests"
            billing_period = "usage"
        elif any(k in raw_unit_frag for k in ("1k", "1,000")) and any(
            r in raw_unit_frag for r in ("req", "call")
        ):
            unit = "1k_requests"
            billing_period = "usage"
        elif any(k in raw_unit_frag for k in ("seat", "user", "member")):
            if any(y in raw_unit_frag for y in ("yr", "year", "annual")):
                unit = "seat_year"
                billing_period = "annual"
            else:
                unit = "seat_month"
                billing_period = "monthly"
        elif "gb" in raw_unit_frag:
            unit = "gb_month"
            billing_period = "usage"
        elif "tb" in raw_unit_frag:
            unit = "tb_month"
            billing_period = "usage"
        elif any(h in raw_unit_frag for h in ("hr", "hour", "vcpu", "gpu")):
            unit = "hour"
            billing_period = "usage"
        elif any(y in raw_unit_frag for y in ("yr", "year", "annual")):
            unit = "year"
            billing_period = "annual"
        elif any(m in raw_unit_frag for m in ("mo", "month")):
            unit = "month"
            billing_period = "monthly"

    if "billed annually" in lower or "per year" in lower:
        billing_period = "annual"
        if unit == "month" and ("/yr" in lower or "/year" in lower or "per year" in lower):
            unit = "year"

    comp_name = default_name
    if comp_name == "base":
        if unit in {"seat_month", "seat_year"}:
            comp_name = "seat"
        elif unit in {"1m_tokens", "1k_tokens"}:
            comp_name = "tokens"
        elif unit in {"1m_requests", "1k_requests"}:
            comp_name = "requests"
        elif unit in {"gb_month", "tb_month"}:
            comp_name = "storage_gb"
        elif unit == "hour":
            comp_name = "compute_hours"

    return PriceComponent(
        name=comp_name,
        amount=amount,
        unit=unit,
        currency=currency,
        billing_period=billing_period,
    )


def parse_quota_value(raw: Any, metric_hint: str = "") -> Quota | None:
    """Parse a quota specification from a scalar, string, or dict."""
    metric = _slugify(metric_hint).replace("-", "_") if metric_hint else "quota"
    if isinstance(raw, dict):
        limit_raw = raw.get("limit")
        unit = str(raw.get("unit", ""))
        m = str(raw.get("metric", metric)).strip().lower().replace(" ", "_")
        if limit_raw is None or str(limit_raw).strip().lower() in {"unlimited", "inf", "none"}:
            return Quota(metric=m, limit=None, unit=unit)
        return Quota(metric=m, limit=float(limit_raw), unit=unit)

    if raw is None:
        return Quota(metric=metric, limit=None, unit="")

    if isinstance(raw, (int, float)):
        return Quota(metric=metric, limit=float(raw), unit="")

    text = str(raw).strip()
    lower = text.lower()
    if lower in {"unlimited", "inf", "infinity", "unmetered", "no limit"}:
        return Quota(metric=metric, limit=None, unit="")

    m_num = re.match(
        r"^(?:up\s+to\s+)?(?P<num>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
        r"(?P<scale>[kmb])?\s*(?P<unit>[a-zA-Z_/ ]+)?$",
        text,
        re.IGNORECASE,
    )
    if not m_num:
        return None

    value = float(m_num.group("num").replace(",", ""))
    scale = (m_num.group("scale") or "").lower()
    unit_raw = (m_num.group("unit") or "").strip().lower()

    # Handle "100 GB" vs "128K tokens" vs "100K requests"
    if scale == "k" and unit_raw not in {"b"}:
        value *= 1_000.0
    elif scale == "m" and unit_raw not in {"b"}:
        value *= 1_000_000.0
    elif scale == "b" and unit_raw not in {""}:
        value *= 1_000_000_000.0
    elif scale in {"k", "m", "b"} and unit_raw == "b":
        # KB / MB / GB handled as storage unit
        unit_raw = f"{scale}b"

    # Extract concise unit label
    unit_clean = ""
    if any(u in unit_raw for u in ("tb", "terabyte")):
        unit_clean = "tb"
    elif any(u in unit_raw for u in ("gb", "gigabyte")):
        unit_clean = "gb"
    elif any(u in unit_raw for u in ("mb", "megabyte")):
        unit_clean = "mb"
    elif any(u in unit_raw for u in ("token", "tok", "ctx", "context")):
        unit_clean = "tokens"
    elif any(u in unit_raw for u in ("req", "call")):
        unit_clean = "requests"
    elif any(u in unit_raw for u in ("seat", "user", "member")):
        unit_clean = "seats"
    elif unit_raw:
        unit_clean = unit_raw.split()[0]

    return Quota(metric=metric, limit=value, unit=unit_clean)


# ---------------------------------------------------------------------------
# HTML Pricing Table & Card Extractor
# ---------------------------------------------------------------------------


class _PricingHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser capturing tables and pricing cards."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._in_table = False
        self._current_table: list[list[str]] = []
        self._current_row: list[str] | None = None
        self._in_cell = False
        self._cell_buf: list[str] = []

        # Also capture heading/price/list sections for non-table pricing cards
        self.cards: list[dict[str, Any]] = []
        self._card_depth = 0
        self._active_card: dict[str, Any] | None = None
        self._capture_tag: str | None = None
        self._tag_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = attr_map.get("class", "").lower()

        if tag == "table":
            self._in_table = True
            self._current_table = []
        elif self._in_table and tag == "tr":
            self._current_row = []
        elif self._in_table and tag in {"td", "th"}:
            self._in_cell = True
            self._cell_buf = []

        # Card detection (div/section/article with pricing/plan/tier class or data-plan)
        if not self._in_table and tag in {"div", "section", "article"}:
            if self._active_card is not None:
                self._card_depth += 1
            elif (
                any(
                    kw in classes for kw in ("pricing-card", "plan-card", "tier-card", "price-card")
                )
                or "data-plan" in attr_map
            ):
                self._active_card = {
                    "title": attr_map.get("data-plan", ""),
                    "texts": [],
                    "bullets": [],
                }
                self._card_depth = 1
        elif self._active_card is not None and tag in {"h1", "h2", "h3", "h4", "li", "p", "span"}:
            self._capture_tag = tag
            self._tag_buf = []

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "table" and self._in_table:
            if self._current_table:
                self.tables.append(self._current_table)
            self._in_table = False
            self._current_table = []
            self._current_row = None
            self._in_cell = False
        elif self._in_table and tag == "tr" and self._current_row is not None:
            if any(cell.strip() for cell in self._current_row):
                self._current_table.append(self._current_row)
            self._current_row = None
        elif self._in_table and tag in {"td", "th"} and self._in_cell:
            text = " ".join("".join(self._cell_buf).split())
            if self._current_row is not None:
                self._current_row.append(text)
            self._in_cell = False
            self._cell_buf = []

        if self._active_card is not None:
            if self._capture_tag == tag:
                text = " ".join("".join(self._tag_buf).split())
                if text:
                    if tag in {"h1", "h2", "h3", "h4"} and not self._active_card["title"]:
                        self._active_card["title"] = text
                    elif tag == "li":
                        self._active_card["bullets"].append(text)
                    else:
                        self._active_card["texts"].append(text)
                self._capture_tag = None
                self._tag_buf = []
            if tag in {"div", "section", "article"}:
                self._card_depth -= 1
                if self._card_depth <= 0:
                    if self._active_card["title"]:
                        self.cards.append(self._active_card)
                    self._active_card = None
                    self._card_depth = 0

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._cell_buf.append(data)
        if self._active_card is not None and self._capture_tag is not None:
            self._tag_buf.append(data)


def _infer_column_unit(header: str) -> tuple[str, str]:
    """Infer (component_name, unit) from an HTML table column header."""
    h = header.lower()
    if "input" in h and ("tok" in h or "1m" in h or "1k" in h or "price" in h or "$" in h):
        if "cached" in h:
            return ("cached_input_tokens", "1k_tokens" if "1k" in h else "1m_tokens")
        return ("input_tokens", "1k_tokens" if "1k" in h else "1m_tokens")
    if "output" in h and ("tok" in h or "1m" in h or "1k" in h or "price" in h or "$" in h):
        return ("output_tokens", "1k_tokens" if "1k" in h else "1m_tokens")
    if "cached" in h:
        return ("cached_input_tokens", "1k_tokens" if "1k" in h else "1m_tokens")
    if "seat" in h or "user" in h:
        return (
            "seat",
            "seat_year" if ("yr" in h or "year" in h or "annual" in h) else "seat_month",
        )
    if "hour" in h or "/hr" in h:
        return ("compute_hours", "hour")
    if "storage" in h or "gb" in h:
        return ("storage_gb", "gb_month")
    if "request" in h or "call" in h:
        return ("requests", "1k_requests" if "1k" in h else "1m_requests")
    if "annual" in h or "year" in h:
        return ("base", "year")
    return ("base", "month")


def _is_truthy_feature_cell(cell: str) -> bool | None:
    lower = cell.strip().lower()
    if lower in {"✓", "✔", "yes", "true", "included", "y"}:
        return True
    if lower in {"✗", "✘", "x", "no", "false", "-", "—", "–", "n/a", ""}:
        return False
    return None


def _extract_items_from_table(
    rows: list[list[str]],
    category: str,
    currency: str,
) -> list[PricingItem]:
    """Convert an HTML table into PricingItem objects (handles row or matrix layouts)."""
    if len(rows) < 2 or len(rows[0]) < 2:
        return []

    headers = rows[0]
    body = rows[1:]
    first_header = headers[0].strip().lower()

    # Heuristic: column-oriented comparison matrix if first column header is Feature/Metric/Plan
    # and the first data row contains prices across columns 1..N.
    is_matrix = first_header in {"feature", "features", "metric", "plan", "capability", ""} and any(
        row and any(k in row[0].lower() for k in ("price", "cost", "monthly", "annual"))
        for row in body[:3]
    )

    if is_matrix:
        items_by_col: dict[int, dict[str, Any]] = {}
        for col_idx in range(1, len(headers)):
            plan_name = headers[col_idx].strip()
            if not plan_name:
                continue
            items_by_col[col_idx] = {
                "name": plan_name,
                "components": [],
                "quotas": {},
                "features": [],
            }

        for row in body:
            if not row:
                continue
            row_label = row[0].strip()
            row_lower = row_label.lower()
            for col_idx, bucket in items_by_col.items():
                if col_idx >= len(row):
                    continue
                cell = row[col_idx].strip()
                if not cell:
                    continue
                if any(k in row_lower for k in ("price", "cost", "rate", "billing")):
                    comp_name, default_unit = _infer_column_unit(row_label)
                    comp = parse_price_expression(
                        cell,
                        default_currency=currency,
                        default_unit=default_unit,
                        default_name=comp_name,
                    )
                    if comp is not None:
                        bucket["components"].append(comp)
                else:
                    truthy = _is_truthy_feature_cell(cell)
                    if truthy is True:
                        bucket["features"].append(row_label)
                    elif truthy is False:
                        continue
                    else:
                        quota = parse_quota_value(cell, metric_hint=row_label)
                        if quota is not None:
                            bucket["quotas"][quota.metric] = quota
                        else:
                            bucket["features"].append(f"{row_label}: {cell}")

        return [
            PricingItem(
                id=_slugify(b["name"]),
                name=b["name"],
                category=category,
                components=tuple(b["components"]),
                quotas=b["quotas"],
                features=tuple(b["features"]),
            )
            for b in items_by_col.values()
        ]

    # Row-oriented table (e.g. LLM models, cloud SKUs, or SaaS plan rows)
    items: list[PricingItem] = []
    for row in body:
        if not row or not row[0].strip():
            continue
        name = row[0].strip()
        components: list[PriceComponent] = []
        quotas: dict[str, Quota] = {}
        features: list[str] = []

        for col_idx in range(1, min(len(headers), len(row))):
            header = headers[col_idx].strip()
            h_lower = header.lower()
            cell = row[col_idx].strip()
            if not cell:
                continue

            is_price_col = any(
                k in h_lower
                for k in (
                    "price",
                    "cost",
                    "rate",
                    "input",
                    "output",
                    "cached",
                    "$",
                    "usd",
                    "/hr",
                    "/mo",
                )
            )
            if is_price_col:
                comp_name, default_unit = _infer_column_unit(header)
                comp = parse_price_expression(
                    cell,
                    default_currency=currency,
                    default_unit=default_unit,
                    default_name=comp_name,
                )
                if comp is not None:
                    components.append(comp)
                    continue

            if "feature" in h_lower or "included" in h_lower:
                for part in re.split(r"[,;•]", cell):
                    part_clean = part.strip()
                    if part_clean:
                        features.append(part_clean)
                continue

            truthy = _is_truthy_feature_cell(cell)
            if truthy is True:
                features.append(header)
            elif truthy is False:
                continue
            else:
                quota = parse_quota_value(cell, metric_hint=header)
                if quota is not None:
                    quotas[quota.metric] = quota
                else:
                    features.append(f"{header}: {cell}")

        items.append(
            PricingItem(
                id=_slugify(name),
                name=name,
                category=category,
                components=tuple(components),
                quotas=quotas,
                features=tuple(features),
            )
        )
    return items


def _extract_items_from_cards(
    cards: list[dict[str, Any]],
    category: str,
    currency: str,
) -> list[PricingItem]:
    items: list[PricingItem] = []
    for card in cards:
        title = card["title"].strip()
        if not title:
            continue
        components: list[PriceComponent] = []
        quotas: dict[str, Quota] = {}
        features: list[str] = []

        for text in card["texts"]:
            comp = parse_price_expression(text, default_currency=currency)
            if comp is not None:
                components.append(comp)

        for bullet in card["bullets"]:
            # Try to detect quota bullets like "100,000 API calls" or "50 GB storage"
            m_q = re.match(
                r"^(?:up to\s+)?(?P<val>(?:\d{1,3}(?:,\d{3})*|\d+)(?:\.\d+)?"
                r"\s*[kmb]?\s*(?:gb|tb|mb)?|unlimited)\s+"
                r"(?P<metric>[a-zA-Z][a-zA-Z0-9 _/-]+)$",
                bullet.strip(),
                re.IGNORECASE,
            )
            if m_q:
                metric_text = m_q.group("metric").strip()
                q = parse_quota_value(m_q.group("val"), metric_hint=metric_text)
                if q is not None:
                    quotas[q.metric] = q
                    continue
            features.append(bullet.strip())

        items.append(
            PricingItem(
                id=_slugify(title),
                name=title,
                category=category,
                components=tuple(components),
                quotas=quotas,
                features=tuple(features),
            )
        )
    return items


def extract_snapshot_from_html(
    html_text: str,
    provider: str = "unknown",
    category: str = "saas",
    currency: str = "USD",
    captured_at: str | None = None,
    source: str = "",
) -> PricingSnapshot:
    """Extract a structured PricingSnapshot from raw HTML pricing tables or cards."""
    parser = _PricingHTMLParser()
    parser.feed(html_text)
    parser.close()

    items: list[PricingItem] = []
    for table in parser.tables:
        items.extend(_extract_items_from_table(table, category=category, currency=currency))

    if not items and parser.cards:
        items.extend(_extract_items_from_cards(parser.cards, category=category, currency=currency))

    if not items:
        raise ParseError("No recognizable pricing tables or pricing cards found in HTML input.")

    ts = captured_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return PricingSnapshot(
        provider=provider,
        captured_at=ts,
        currency=currency.upper(),
        source=source,
        items=tuple(items),
    )


# ---------------------------------------------------------------------------
# Dict / File Loaders for PricingSnapshot & WorkloadProfile
# ---------------------------------------------------------------------------


def _build_component(raw: dict[str, Any], default_currency: str) -> PriceComponent:
    if not isinstance(raw, dict):
        raise ParseError(f"Price component must be an object, got: {type(raw).__name__}")
    if "name" not in raw:
        raise ParseError("Price component is missing required field 'name'.")

    raw_tiers = raw.get("tiers") or []
    tiers: list[UsageTier] = []
    for t in raw_tiers:
        if not isinstance(t, dict) or "unit_price" not in t:
            raise ParseError(f"Invalid usage tier entry: {t!r}")
        up_to_raw = t.get("up_to")
        up_to = None if up_to_raw is None else float(up_to_raw)
        tiers.append(
            UsageTier(
                up_to=up_to,
                unit_price=float(t["unit_price"]),
                flat_fee=float(t.get("flat_fee", 0.0)),
            )
        )

    amount = float(raw.get("amount", tiers[0].unit_price if tiers else 0.0))
    return PriceComponent(
        name=str(raw["name"]),
        amount=amount,
        unit=str(raw.get("unit", "month")),
        currency=str(raw.get("currency", default_currency)).upper(),
        billing_period=str(raw.get("billing_period", "monthly")),
        tiers=tuple(tiers),
    )


def _build_item(raw: dict[str, Any], default_currency: str) -> PricingItem:
    if not isinstance(raw, dict):
        raise ParseError(f"Pricing item must be an object, got: {type(raw).__name__}")
    name = str(raw.get("name") or raw.get("id") or "").strip()
    if not name:
        raise ParseError("Pricing item must define 'name' or 'id'.")
    item_id = str(raw.get("id") or _slugify(name))
    category = str(raw.get("category", "saas"))

    components: list[PriceComponent] = []
    if "components" in raw and raw["components"] is not None:
        if not isinstance(raw["components"], list):
            raise ParseError(f"'components' for item {name!r} must be a list.")
        components = [_build_component(c, default_currency) for c in raw["components"]]
    else:
        # Convenient shorthand fields for concise JSON/YAML snapshots
        shorthands: list[tuple[str, str, str, str]] = [
            ("price_monthly", "base", "month", "monthly"),
            ("price_annual", "base", "year", "annual"),
            ("seat_monthly", "seat", "seat_month", "monthly"),
            ("seat_annual", "seat", "seat_year", "annual"),
            ("input_per_1m", "input_tokens", "1m_tokens", "usage"),
            ("output_per_1m", "output_tokens", "1m_tokens", "usage"),
            ("cached_input_per_1m", "cached_input_tokens", "1m_tokens", "usage"),
            ("input_per_1k", "input_tokens", "1k_tokens", "usage"),
            ("output_per_1k", "output_tokens", "1k_tokens", "usage"),
            ("price_per_hour", "compute_hours", "hour", "usage"),
            ("storage_per_gb", "storage_gb", "gb_month", "usage"),
        ]
        for field_key, comp_name, unit, billing in shorthands:
            if field_key in raw and raw[field_key] is not None:
                components.append(
                    PriceComponent(
                        name=comp_name,
                        amount=float(raw[field_key]),
                        unit=unit,
                        currency=default_currency,
                        billing_period=billing,
                    )
                )

    quotas: dict[str, Quota] = {}
    raw_quotas = raw.get("quotas") or {}
    if not isinstance(raw_quotas, dict):
        raise ParseError(f"'quotas' for item {name!r} must be a mapping.")
    for q_key, q_val in raw_quotas.items():
        parsed_q = parse_quota_value(q_val, metric_hint=str(q_key))
        if parsed_q is not None:
            quotas[parsed_q.metric] = parsed_q

    raw_features = raw.get("features") or []
    if not isinstance(raw_features, list):
        raise ParseError(f"'features' for item {name!r} must be a list.")
    features = tuple(str(f) for f in raw_features)

    metadata = raw.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise ParseError(f"'metadata' for item {name!r} must be a mapping.")

    return PricingItem(
        id=item_id,
        name=name,
        category=category,
        components=tuple(components),
        quotas=quotas,
        features=features,
        metadata=dict(metadata),
    )


def load_snapshot_from_dict(data: dict[str, Any], source: str = "") -> PricingSnapshot:
    """Validate and construct a PricingSnapshot from a parsed dict."""
    if not isinstance(data, dict):
        raise ParseError("Snapshot root must be a JSON/YAML object.")
    provider = str(data.get("provider", "")).strip()
    if not provider:
        raise ParseError("Snapshot is missing required field 'provider'.")

    captured_at = str(
        data.get("captured_at") or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    currency = str(data.get("currency", "USD")).upper()
    raw_items = data.get("items")
    if raw_items is None:
        raw_items = data.get("plans") or data.get("models") or data.get("skus")
    if not isinstance(raw_items, list):
        raise ParseError("Snapshot must contain an 'items' (or 'plans'/'models'/'skus') list.")

    items = tuple(_build_item(item, currency) for item in raw_items)
    return PricingSnapshot(
        provider=provider,
        captured_at=captured_at,
        currency=currency,
        source=str(data.get("source") or source),
        items=items,
    )


def load_snapshot(
    path: str | Path,
    provider_override: str | None = None,
    category_override: str = "saas",
) -> PricingSnapshot:
    """Load a PricingSnapshot from a .json, .yaml/.yml, or .html/.htm file."""
    file_path = Path(path)
    if not file_path.exists():
        raise ParseError(f"Snapshot file not found: {file_path}")

    text = file_path.read_text(encoding="utf-8")
    suffix = file_path.suffix.lower()

    if suffix in {".html", ".htm"}:
        return extract_snapshot_from_html(
            text,
            provider=provider_override or file_path.stem,
            category=category_override,
            source=str(file_path),
        )

    if suffix == ".json":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ParseError(f"Invalid JSON in {file_path}: {exc}") from exc
        snap = load_snapshot_from_dict(data, source=str(file_path))
    elif suffix in {".yaml", ".yml"}:
        data = parse_yaml(text)
        snap = load_snapshot_from_dict(data, source=str(file_path))
    else:
        # Auto-detect JSON vs HTML vs YAML
        stripped = text.lstrip()
        if stripped.startswith("{"):
            try:
                data = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ParseError(f"Invalid JSON in {file_path}: {exc}") from exc
            snap = load_snapshot_from_dict(data, source=str(file_path))
        elif stripped.startswith("<"):
            return extract_snapshot_from_html(
                text,
                provider=provider_override or file_path.stem,
                category=category_override,
                source=str(file_path),
            )
        else:
            data = parse_yaml(text)
            snap = load_snapshot_from_dict(data, source=str(file_path))

    if provider_override:
        return PricingSnapshot(
            provider=provider_override,
            captured_at=snap.captured_at,
            currency=snap.currency,
            source=snap.source,
            items=snap.items,
        )
    return snap


def load_workload_from_dict(data: dict[str, Any]) -> WorkloadProfile:
    """Validate and build a WorkloadProfile from a parsed dict."""
    if not isinstance(data, dict):
        raise ParseError("Workload profile root must be an object.")
    name = str(data.get("name", "default-workload"))
    custom = data.get("custom_usage") or {}
    if not isinstance(custom, dict):
        raise ParseError("'custom_usage' must be a mapping of metric -> monthly quantity.")

    return WorkloadProfile(
        name=name,
        seats=float(data.get("seats", 0.0)),
        input_tokens=float(data.get("input_tokens", 0.0)),
        output_tokens=float(data.get("output_tokens", 0.0)),
        cached_input_tokens=float(data.get("cached_input_tokens", 0.0)),
        requests=float(data.get("requests", 0.0)),
        storage_gb=float(data.get("storage_gb", 0.0)),
        compute_hours=float(data.get("compute_hours", 0.0)),
        billing_preference=str(data.get("billing_preference", "monthly")).lower(),
        custom_usage={str(k).strip().lower(): float(v) for k, v in custom.items()},
    )


def load_workload(path: str | Path) -> WorkloadProfile:
    """Load a WorkloadProfile from a JSON or YAML file."""
    file_path = Path(path)
    if not file_path.exists():
        raise ParseError(f"Workload file not found: {file_path}")
    text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() == ".json" or text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ParseError(f"Invalid JSON in workload file {file_path}: {exc}") from exc
    else:
        data = parse_yaml(text)
    return load_workload_from_dict(data)
