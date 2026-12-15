"""End-to-end CLI tests covering subcommands, formats, and exit codes."""

import json
from pathlib import Path

import pytest

from pricing_diff_watch.cli import EXIT_ALERT, EXIT_ERROR, EXIT_OK, main


def _write_json(path: Path, data: dict) -> Path:
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def test_cli_diff_exit_codes_and_json_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _write_json(
        tmp_path / "before.json",
        {
            "provider": "CloudDB",
            "captured_at": "2026-01-01T00:00:00Z",
            "items": [
                {
                    "id": "pro",
                    "name": "Pro",
                    "price_monthly": 40.0,
                    "quotas": {"storage_gb": 100},
                }
            ],
        },
    )
    after = _write_json(
        tmp_path / "after.json",
        {
            "provider": "CloudDB",
            "captured_at": "2026-04-01T00:00:00Z",
            "items": [
                {
                    "id": "pro",
                    "name": "Pro",
                    "price_monthly": 50.0,
                    "quotas": {"storage_gb": 50},
                }
            ],
        },
    )

    rc = main(["diff", str(before), str(after), "--format", "json", "--fail-on-hike"])
    assert rc == EXIT_ALERT
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["summary"]["price_increases"] == 2  # direct hike + shrinkflation effective hike
    assert payload["summary"]["shrinkflation_events"] == 1
    assert payload["summary"]["max_pct_increase"] == pytest.approx(25.0)

    # With threshold above 25%, --fail-on-hike alone returns EXIT_OK
    rc_ok = main(["diff", str(before), str(after), "--fail-on-hike", "--threshold", "30"])
    assert rc_ok == EXIT_OK
    capsys.readouterr()

    # With --fail-on-shrinkflation, triggers EXIT_ALERT
    rc_shrink = main(["diff", str(before), str(after), "--fail-on-shrinkflation"])
    assert rc_shrink == EXIT_ALERT


def test_cli_extract_and_normalize_html(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    html_file = tmp_path / "pricing.html"
    html_file.write_text(
        """
        <table>
          <tr><th>Model</th><th>Input / 1K tokens</th><th>Output / 1K tokens</th></tr>
          <tr><td>Fast-1</td><td>$0.001</td><td>$0.004</td></tr>
        </table>
        """,
        encoding="utf-8",
    )
    out_file = tmp_path / "extracted.json"
    rc = main(
        [
            "extract",
            str(html_file),
            "--provider",
            "FastAI",
            "--category",
            "llm",
            "--normalize",
            "--format",
            "json",
            "-o",
            str(out_file),
        ]
    )
    assert rc == EXIT_OK
    extracted = json.loads(out_file.read_text(encoding="utf-8"))
    assert extracted["provider"] == "FastAI"
    comps = {c["name"]: c for c in extracted["items"][0]["components"]}
    assert comps["input_tokens"]["unit"] == "1m_tokens"
    assert comps["input_tokens"]["amount"] == pytest.approx(1.0)

    rc_norm = main(["normalize", str(out_file), "--format", "text"])
    assert rc_norm == EXIT_OK
    assert "FastAI" in capsys.readouterr().out


def test_cli_compare_and_impact(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    snap1 = _write_json(
        tmp_path / "v1.json",
        {
            "provider": "AlphaLLM",
            "captured_at": "2026-01-01T00:00:00Z",
            "items": [
                {
                    "id": "alpha-1",
                    "name": "Alpha-1",
                    "category": "llm",
                    "input_per_1m": 2.0,
                    "output_per_1m": 8.0,
                }
            ],
        },
    )
    snap2 = _write_json(
        tmp_path / "v2.json",
        {
            "provider": "AlphaLLM",
            "captured_at": "2026-05-01T00:00:00Z",
            "items": [
                {
                    "id": "alpha-1",
                    "name": "Alpha-1",
                    "category": "llm",
                    "input_per_1m": 2.5,
                    "output_per_1m": 10.0,
                }
            ],
        },
    )
    workload = tmp_path / "workload.yaml"
    workload.write_text(
        """
        name: batch-pipeline
        input_tokens: 100000000
        output_tokens: 20000000
        """,
        encoding="utf-8",
    )

    rc_cmp = main(["compare", "-w", str(workload), str(snap1), str(snap2), "--format", "markdown"])
    assert rc_cmp == EXIT_OK
    md_out = capsys.readouterr().out
    assert "## Workload Cost Comparison: batch-pipeline" in md_out

    rc_imp = main(
        [
            "impact",
            str(snap1),
            str(snap2),
            "-w",
            str(workload),
            "--format",
            "json",
            "--fail-on-increase",
        ]
    )
    assert rc_imp == EXIT_ALERT
    imp_data = json.loads(capsys.readouterr().out)
    # Before: 100*2 + 20*8 = 360; After: 100*2.5 + 20*10 = 450 -> +90/mo
    assert imp_data["deltas"][0]["monthly_delta"] == pytest.approx(90.0)


def test_cli_returns_error_on_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(["normalize", "nonexistent_snapshot_file.json"])
    assert rc == EXIT_ERROR
    assert "error:" in capsys.readouterr().err
