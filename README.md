# pricing-diff-watch

Structured SaaS/API pricing-table snapshotter, normalized per-unit cost comparator, and silent price-hike diff CLI.

`pricing-diff-watch` captures pricing catalogs from JSON, YAML, or raw HTML pricing tables, normalizes mixed billing units into canonical bases, diffs snapshots to expose direct price hikes, quota shrinkflation, renamed tiers, and removed features, and calculates exact workload cost deltas across providers. Runs on Python 3.10+ with zero third-party runtime dependencies.

## Architecture

```
  HTML table / cards   JSON / YAML snapshot     Workload profile
          |                     |                      |
          v                     v                      v
  +-----------------------------------+        +---------------+
  |  parsers.py (HTMLParser / YAML)   |        | load_workload |
  +-----------------------------------+        +---------------+
                    |                                  |
                    v                                  |
  +-----------------------------------+                |
  |  normalizer.py                    |                |
  |  - annual -> monthly              |                |
  |  - per-1K -> per-1M tokens/reqs   |                |
  |  - TB/MB -> GB-month              |                |
  |  - graduated usage-tier math      |                |
  +-----------------------------------+                |
             |                    |                    |
             v                    v                    v
  +--------------------+   +-----------------------------------+
  |  differ.py         |   |  calculator.py                    |
  |  - rename matching |   |  - cross-provider cost ranking    |
  |  - hike detection  |   |  - quota compliance validation    |
  |  - shrinkflation   |   |  - before/after bill impact delta |
  |  - feature diffs   |   +-----------------------------------+
  +--------------------+                    |
             |                              |
             +--------------+---------------+
                            v
                 +--------------------+
                 |  reporter.py / CLI |
                 |  text | md | json  |
                 +--------------------+
```

## Installation

```bash
pip install git+https://github.com/amanhammadK/pricing-diff-watch.git
```

For local development:

```bash
git clone https://github.com/amanhammadK/pricing-diff-watch.git
cd pricing-diff-watch
pip install -e ".[dev]"
```

## Snapshot Schema

Snapshots can be authored in JSON or YAML (parsed with a built-in stdlib parser) or extracted directly from saved HTML pricing pages.

```yaml
provider: PulseAPI
captured_at: "2026-01-15T00:00:00Z"
currency: USD
items:
  - id: pro
    name: Pro
    category: saas
    price_monthly: 49.0
    seat_monthly: 15.0
    quotas:
      included_seats: 5
      seats: 25
      api_calls: 100000
    features:
      - SSO
      - Audit Logs
      - Webhooks
```

Shorthand keys (`price_monthly`, `price_annual`, `seat_monthly`, `seat_annual`, `input_per_1m`, `output_per_1m`, `cached_input_per_1m`, `input_per_1k`, `output_per_1k`, `price_per_hour`, `storage_per_gb`) expand into full `PriceComponent` entries automatically. Explicit `components` lists also support graduated `tiers`:

```json
{
  "name": "storage_gb",
  "unit": "gb_month",
  "billing_period": "usage",
  "tiers": [
    {"up_to": 100, "unit_price": 0.10},
    {"up_to": null, "unit_price": 0.05}
  ]
}
```

## CLI Usage

### 1. Extract and normalize an HTML pricing page

```bash
pricing-diff-watch extract llm_pricing.html \
  --provider NovaAI \
  --category llm \
  --normalize \
  --format json \
  -o snapshots/nova_2026_06.json
```

### 2. Diff two snapshots for price hikes and shrinkflation

```bash
pricing-diff-watch diff snapshots/pulse_jan.yaml snapshots/pulse_may.yaml \
  --fail-on-hike \
  --fail-on-shrinkflation
```

Sample output:

```
Pricing Diff Report: PulseAPI
Window: 2026-01-15T00:00:00Z -> 2026-05-01T00:00:00Z
Summary: 4 change(s) | 3 price hike(s) | 3 shrinkflation event(s) | 1 removed feature(s) | 1 renamed tier(s)

Severity | Kind            | Plan/SKU | Change | Flags              | Details
---------+-----------------+----------+--------+--------------------+---------------------------------------------------------------------------------
CRITICAL | quota_shrinkage | Growth   | -50.0% | HIKE,SHRINKFLATION | Growth: shrinkflation on 'api_calls' (100000 -> 50000, -50.0%) (effective unit cost +100.0%).
HIGH     | price_increase  | Growth   | +20.4% | HIKE               | Growth (base): normalized rate rose from 49 to 59 USD/month (+20.4%).
MEDIUM   | feature_removed | Growth   | -      | SHRINKFLATION      | Growth: feature removed - 'Audit Logs'.
MEDIUM   | tier_renamed    | Growth   | -      | -                  | Tier renamed: 'Pro' -> 'Growth' (structural similarity 78%).
```

When `--fail-on-hike` or `--fail-on-shrinkflation` triggers, the CLI exits with status code `2` so scheduled CI checks or FinOps pipelines can alert automatically.

### 3. Compare providers for a workload profile

```bash
pricing-diff-watch compare \
  --workload workload.yaml \
  snapshots/provider_a.json \
  snapshots/provider_b.json
```

Sample output:

```
Workload Cost Comparison: rag-prod
Billing Preference: monthly

Rank | Provider  | Plan/SKU | Monthly    | Annual       | Vs Cheapest | Quota Status
-----+-----------+----------+------------+--------------+-------------+-------------
1    | ProviderA | A-Pro    | USD 234.00 | USD 2,808.00 | baseline    | OK
2    | ProviderB | B-Pro    | USD 350.00 | USD 4,200.00 | +116.00     | OK
```

### 4. Calculate before-vs-after bill impact for a workload

```bash
pricing-diff-watch impact snapshots/v1.json snapshots/v2.json \
  --workload workload.yaml \
  --fail-on-increase
```

## Subcommand Reference

| Subcommand | Purpose | Key Flags |
| --- | --- | --- |
| `extract <html_file>` | Extract pricing tables or cards from HTML into a snapshot | `--provider`, `--category`, `--normalize`, `--format json\|text`, `-o` |
| `normalize <snapshot>` | Normalize JSON/YAML/HTML units and quotas into canonical bases | `--provider`, `--format json\|text`, `-o` |
| `diff <before> <after>` | Detect price hikes, shrinkflation, renamed tiers, removed features | `--format text\|json\|markdown`, `--rename-threshold`, `--fail-on-hike`, `--fail-on-shrinkflation`, `--threshold`, `-o` |
| `compare -w <workload> <snapshots...>` | Rank monthly and annual workload costs across providers | `-w/--workload`, `--category`, `--include-over-quota`, `--format text\|json\|markdown`, `-o` |
| `impact <before> <after> -w <workload>` | Compute before-vs-after monthly and annual cost deltas | `-w/--workload`, `--rename-threshold`, `--fail-on-increase`, `--format text\|json\|markdown`, `-o` |

### Exit Codes

| Code | Meaning |
| --- | --- |
| `0` | Success (or no alert threshold exceeded) |
| `1` | Input, parsing, or file I/O error |
| `2` | Alert triggered (`--fail-on-hike`, `--fail-on-shrinkflation`, or `--fail-on-increase`) |

## Development

```bash
ruff format --check src tests
ruff check src tests
pytest -q
python -m pricing_diff_watch --help
```

## License

MIT. See [LICENSE](LICENSE).
