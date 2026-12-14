"""Comprehensive TDD test suite for the API Latency SLA Monitor CLI (`alerts.py`).

Uses only Python's standard library `unittest` so it runs from a clean download
with zero external installations (`python -m unittest discover -v` or
`python -m unittest test_alerts.py -v`).
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import alerts

ROOT_DIR = Path(__file__).resolve().parent
CLI_SCRIPT = ROOT_DIR / "alerts.py"


def run_evaluate(
    csv_text: str,
    rules: object,
    *,
    encoding: str = "utf-8",
) -> list[str]:
    """Write temporary CSV/JSON files and invoke `alerts.evaluate_files`."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        csv_path = tmp_dir / "telemetry.csv"
        rules_path = tmp_dir / "rules.json"
        csv_path.write_text(csv_text, encoding=encoding)
        rules_path.write_text(json.dumps(rules), encoding=encoding)
        return alerts.evaluate_files(str(csv_path), str(rules_path))


def run_cli(
    csv_text: str,
    rules_text: str,
    *,
    encoding: str = "utf-8",
) -> subprocess.CompletedProcess[str]:
    """Run `python alerts.py <csv> <rules>` in a subprocess and capture outputs."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        csv_path = tmp_dir / "telemetry.csv"
        rules_path = tmp_dir / "rules.json"
        csv_path.write_text(csv_text, encoding=encoding)
        rules_path.write_text(rules_text, encoding=encoding)
        return subprocess.run(
            [sys.executable, str(CLI_SCRIPT), str(csv_path), str(rules_path)],
            capture_output=True,
            text=True,
            check=False,
        )


PDF_RULES = [
    {
        "id": "1",
        "endpoint": "/v1/payments",
        "type": "sla_breach",
        "max_ms": 300,
        "consecutive_days": 2,
        "cooldown_days": 3,
    },
    {
        "id": "2",
        "endpoint": "/v1/orders",
        "type": "pct_spike",
        "window_days": 5,
        "increase_pct": 25,
        "min_baseline_ms": 200,
    },
    {
        "id": "3",
        "endpoint": "/v1/payments",
        "type": "error_budget_burn",
        "window_days": 7,
        "max_avg_error_rate": 0.015,
    },
    {
        "id": "4",
        "endpoint": "/v1/orders",
        "type": "p95_volatility",
        "window_days": 4,
        "max_range_ms": 120,
    },
]


class TestEndToEndBaseline(unittest.TestCase):
    """Group 1: PDF baseline, synthetic demo dataset, quiet days, and empty configs."""

    def test_pdf_explicit_four_rows_only(self) -> None:
        """Exact 4 telemetry rows shown in the PDF only fire rule 1 on 2026-09-03."""
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,180,0.004\n"
            "2026-09-01,/v1/orders,240,0.012\n"
            "2026-09-02,/v1/payments,310,0.006\n"
            "2026-09-03,/v1/payments,325,0.008\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, PDF_RULES),
            ["2026-09-03 1 /v1/payments sla_breach > 300ms (2d)"],
        )

    def test_synthetic_demo_dataset_produces_pdf_example_alerts(self) -> None:
        """Synthetic 9-day dataset (not in the PDF) independently triggers all 4 alerts.

        Manual verification:
        - /v1/payments p95: [180, 310, 325, 250, 250, 250, 250]
          -> Rule 1 fires 2026-09-03 (310, 325 > 300 for 2d); then recovers at 250.
        - /v1/payments err: [0.004, 0.006, 0.008, 0.020, 0.020, 0.020, 0.034]
          -> 7d sum = 0.112, mean = 0.016 > 0.015 on 2026-09-07 -> Rule 3 fires 2026-09-07.
        - /v1/orders p95: [240, 200, 200, 180, 180, 250, 280, 280, 159]
          -> 09-06: prior 5d mean = 1000/5 = 200 >= 200; 250 >= 200*1.25 -> Rule 2 fires 09-06.
          -> 09-07: prior 5d mean = 1010/5 = 202; 280 >= 252.5 (still spiking, no re-fire).
          -> 09-08: prior 5d mean = 1090/5 = 218; 280 >= 272.5 (still spiking, no re-fire).
          -> 09-09: prior 5d mean = 1170/5 = 234; 159 < 292.5 (recovers).
          -> Volatility 4d [06..09] = [250, 280, 280, 159]; range = 280-159 = 121 > 120
             (earlier 4d windows had ranges 60, 20, 70, 100, 100 <= 120) -> Rule 4 fires 09-09.
        """
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-07,/v1/payments,250,0.034\n"
            "2026-09-01,/v1/payments,180,0.004\n"
            "2026-09-01,/v1/orders,240,0.012\n"
            "2026-09-02,/v1/payments,310,0.006\n"
            "2026-09-03,/v1/payments,325,0.008\n"
            "2026-09-04,/v1/payments,250,0.020\n"
            "2026-09-05,/v1/payments,250,0.020\n"
            "2026-09-06,/v1/payments,250,0.020\n"
            "2026-09-02,/v1/orders,200,0.012\n"
            "2026-09-03,/v1/orders,200,0.012\n"
            "2026-09-04,/v1/orders,180,0.012\n"
            "2026-09-05,/v1/orders,180,0.012\n"
            "2026-09-06,/v1/orders,250,0.012\n"
            "2026-09-07,/v1/orders,280,0.012\n"
            "2026-09-08,/v1/orders,280,0.012\n"
            "2026-09-09,/v1/orders,159,0.012\n"
        )
        expected = [
            "2026-09-03 1 /v1/payments sla_breach > 300ms (2d)",
            "2026-09-06 2 /v1/orders pct_spike >= 25% (5d)",
            "2026-09-07 3 /v1/payments error_budget_burn > 0.015 (7d)",
            "2026-09-09 4 /v1/orders p95_volatility > 120ms (4d)",
        ]
        self.assertEqual(run_evaluate(csv_text, PDF_RULES), expected)

    def test_quiet_days_and_header_only_csv_print_nothing(self) -> None:
        """Healthy days and empty telemetry rows emit zero stdout lines and exit 0."""
        empty_proc = run_cli(
            "date,endpoint,p95_ms,error_rate\n",
            json.dumps(PDF_RULES),
        )
        self.assertEqual(empty_proc.returncode, 0, empty_proc.stderr)
        self.assertEqual(empty_proc.stdout, "")
        self.assertEqual(empty_proc.stderr, "")

        healthy_proc = run_cli(
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/payments,100,0.001\n"
            "2026-09-02,/v1/payments,110,0.002\n",
            json.dumps(PDF_RULES),
        )
        self.assertEqual(healthy_proc.returncode, 0, healthy_proc.stderr)
        self.assertEqual(healthy_proc.stdout, "")

    def test_empty_rule_list_and_absent_endpoints(self) -> None:
        """Empty rules [] and rules whose endpoints have no telemetry succeed silently."""
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/unmonitored,999,0.9\n"
            "2026-09-02,/v1/unmonitored,999,0.9\n"
        )
        self.assertEqual(run_evaluate(csv_text, []), [])
        absent_rule = [
            {
                "id": "9",
                "endpoint": "/v1/missing",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            }
        ]
        self.assertEqual(run_evaluate(csv_text, absent_rule), [])


class TestSlaBreachRules(unittest.TestCase):
    """Group 2: `sla_breach` state transitions, cooldowns, boundaries, and gaps."""

    def test_strict_greater_than_max_ms_boundary(self) -> None:
        """Exact equality p95_ms == max_ms is NOT a breach and breaks streaks."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/pay",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 2,
                "cooldown_days": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/pay,300,0.0\n"
            "2026-09-02,/v1/pay,300,0.0\n"
            "2026-09-03,/v1/pay,301,0.0\n"
            "2026-09-04,/v1/pay,300,0.0\n"
            "2026-09-05,/v1/pay,301,0.0\n"
        )
        self.assertEqual(run_evaluate(csv_text, rules), [])

    def test_consecutive_days_one_and_cooldown_zero(self) -> None:
        """consecutive_days=1 fires on first hot day; cooldown_days=0 allows re-fire after recovery."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/pay",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 1,
                "cooldown_days": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/pay,305,0.0\n"
            "2026-09-02,/v1/pay,310,0.0\n"  # already in breach -> silent
            "2026-09-03,/v1/pay,250,0.0\n"  # recovers
            "2026-09-04,/v1/pay,320,0.0\n"  # re-entry -> fires
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-01 1 /v1/pay sla_breach > 300ms (1d)",
                "2026-09-04 1 /v1/pay sla_breach > 300ms (1d)",
            ],
        )

    def test_regression_breach_during_cooldown_and_expiry_mid_breach(self) -> None:
        """Breach entering during cooldown sets in_breach=True; cooldown expiry mid-breach must NOT fire.

        Manual trace (max_ms=300, consecutive_days=2, cooldown_days=4):
        - 09-01: 310 -> streak=1, breach=F
        - 09-02: 310 -> streak=2, breach=T (prev=F, never fired) -> FIRES (last_fired=09-02)
        - 09-03: 200 -> streak=0, breach=F (recovered)
        - 09-04: 310 -> streak=1, breach=F
        - 09-05: 310 -> streak=2, breach=T (prev=F, elapsed=3 < 4) -> suppressed, in_breach IS True
        - 09-06: 310 -> streak=3, breach=T (prev=T, elapsed=4 >= 4) -> MUST NOT FIRE (already in breach)
        - 09-07: 200 -> streak=0, breach=F (recovered)
        - 09-08: 310 -> streak=1, breach=F
        - 09-09: 310 -> streak=2, breach=T (prev=F, elapsed=7 >= 4) -> FIRES
        """
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/pay",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 2,
                "cooldown_days": 4,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/pay,310,0.0\n"
            "2026-09-02,/v1/pay,310,0.0\n"
            "2026-09-03,/v1/pay,200,0.0\n"
            "2026-09-04,/v1/pay,310,0.0\n"
            "2026-09-05,/v1/pay,310,0.0\n"
            "2026-09-06,/v1/pay,310,0.0\n"
            "2026-09-07,/v1/pay,200,0.0\n"
            "2026-09-08,/v1/pay,310,0.0\n"
            "2026-09-09,/v1/pay,310,0.0\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-02 1 /v1/pay sla_breach > 300ms (2d)",
                "2026-09-09 1 /v1/pay sla_breach > 300ms (2d)",
            ],
        )

    def test_exact_cooldown_boundary_elapsed_days(self) -> None:
        """At least cooldown_days elapsed means (today - last_fired).days >= cooldown_days."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/pay",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 1,
                "cooldown_days": 3,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/pay,350,0.0\n"  # fires (last_fired=09-01)
            "2026-09-02,/v1/pay,200,0.0\n"  # recovers
            "2026-09-03,/v1/pay,350,0.0\n"  # elapsed=2 < 3 -> suppressed
            "2026-09-04,/v1/pay,200,0.0\n"  # recovers
            "2026-09-05,/v1/pay,350,0.0\n"  # elapsed=4 >= 3 -> fires
            "2026-09-06,/v1/pay,200,0.0\n"  # recovers
            "2026-09-07,/v1/pay,350,0.0\n"  # elapsed=2 < 3 -> suppressed
            "2026-09-08,/v1/pay,200,0.0\n"  # recovers
            "2026-09-09,/v1/pay,350,0.0\n"  # elapsed=4 >= 3 -> fires
        )
        # Also test exact equality elapsed == 3 directly:
        csv_exact = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/pay,350,0.0\n"  # fires (last_fired=09-01)
            "2026-09-02,/v1/pay,200,0.0\n"  # recovers
            "2026-09-03,/v1/pay,200,0.0\n"  # healthy
            "2026-09-04,/v1/pay,350,0.0\n"  # elapsed=3 == cooldown_days -> fires!
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-01 1 /v1/pay sla_breach > 300ms (1d)",
                "2026-09-05 1 /v1/pay sla_breach > 300ms (1d)",
                "2026-09-09 1 /v1/pay sla_breach > 300ms (1d)",
            ],
        )
        self.assertEqual(
            run_evaluate(csv_exact, rules),
            [
                "2026-09-01 1 /v1/pay sla_breach > 300ms (1d)",
                "2026-09-04 1 /v1/pay sla_breach > 300ms (1d)",
            ],
        )

    def test_regression_gap_resets_history_then_evaluates_current_day(self) -> None:
        """High on Sep 1, missing Sep 2, high on Sep 3 and Sep 4 MUST fire on Sep 4.

        Catches two opposing bugs:
        - Not resetting across gaps -> wrongly fires on Sep 3.
        - Resetting without evaluating today -> fails to count Sep 3 as day 1, missing Sep 4.
        """
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/pay",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 2,
                "cooldown_days": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/pay,350,0.0\n"
            "2026-09-03,/v1/pay,350,0.0\n"
            "2026-09-04,/v1/pay,350,0.0\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            ["2026-09-04 1 /v1/pay sla_breach > 300ms (2d)"],
        )

    def test_regression_sla_cooldown_with_gaps_jan_1_3_4_6(self) -> None:
        """Cooldown=3, streak=1, high on Jan 1, 3, 4, 6 fires only Jan 1 and Jan 6.

        - Jan 1: fires (last_fired=Jan 1).
        - Jan 3: gap resets history, enters breach while elapsed=2 < 3 (suppressed).
        - Jan 4: consecutive with Jan 3 -> already in breach on Jan 3 -> suppressed even though elapsed=3.
        - Jan 6: gap resets history, enters fresh breach with elapsed=5 >= 3 -> fires.
        """
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/pay",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 1,
                "cooldown_days": 3,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-01-01,/v1/pay,350,0.0\n"
            "2026-01-03,/v1/pay,350,0.0\n"
            "2026-01-04,/v1/pay,350,0.0\n"
            "2026-01-06,/v1/pay,350,0.0\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-01-01 1 /v1/pay sla_breach > 300ms (1d)",
                "2026-01-06 1 /v1/pay sla_breach > 300ms (1d)",
            ],
        )


class TestWindowedRules(unittest.TestCase):
    """Group 3: Rolling windows, boundaries, gaps, recovery/re-entry, and calendar edge cases."""

    def test_pct_spike_inclusive_thresholds_and_min_baseline_gate(self) -> None:
        """Baseline >= min_baseline_ms and increase >= increase_pct% are both inclusive."""
        rules = [
            {
                "id": "2",
                "endpoint": "/v1/orders",
                "type": "pct_spike",
                "window_days": 3,
                "increase_pct": 25,
                "min_baseline_ms": 200,
            }
        ]
        exact_pass = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/orders,200,0.0\n"
            "2026-09-02,/v1/orders,200,0.0\n"
            "2026-09-03,/v1/orders,200,0.0\n"
            "2026-09-04,/v1/orders,250,0.0\n"
        )
        below_baseline = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/orders,199,0.0\n"
            "2026-09-02,/v1/orders,200,0.0\n"
            "2026-09-03,/v1/orders,200,0.0\n"
            "2026-09-04,/v1/orders,250,0.0\n"
        )
        below_pct = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/orders,200,0.0\n"
            "2026-09-02,/v1/orders,200,0.0\n"
            "2026-09-03,/v1/orders,200,0.0\n"
            "2026-09-04,/v1/orders,249,0.0\n"
        )
        self.assertEqual(
            run_evaluate(exact_pass, rules),
            ["2026-09-04 2 /v1/orders pct_spike >= 25% (3d)"],
        )
        self.assertEqual(run_evaluate(below_baseline, rules), [])
        self.assertEqual(run_evaluate(below_pct, rules), [])

    def test_window_days_one_for_all_windowed_rules(self) -> None:
        """window_days=1 evaluates 1 prior day for pct_spike and current day for inclusive rules."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 1,
                "increase_pct": 50,
                "min_baseline_ms": 100,
            },
            {
                "id": "2",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 1,
                "max_avg_error_rate": 0.015,
            },
            {
                "id": "3",
                "endpoint": "/v1/api",
                "type": "p95_volatility",
                "window_days": 1,
                "max_range_ms": 0,
            },
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.02\n"  # burn fires 09-01
            "2026-09-02,/v1/api,150,0.02\n"  # spike fires 09-02; burn stays True
            # 09-03 missing -> resets windows to undefined
            "2026-09-04,/v1/api,300,0.02\n"  # burn fires 09-04 (fresh 1d window); spike undefined
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-01 2 /v1/api error_budget_burn > 0.015 (1d)",
                "2026-09-02 1 /v1/api pct_spike >= 50% (1d)",
                "2026-09-04 2 /v1/api error_budget_burn > 0.015 (1d)",
            ],
        )

    def test_p95_volatility_strict_greater_than_boundary(self) -> None:
        """max(p95) - min(p95) == max_range_ms does NOT fire; +1ms above DOES fire."""
        rules = [
            {
                "id": "4",
                "endpoint": "/v1/orders",
                "type": "p95_volatility",
                "window_days": 3,
                "max_range_ms": 120,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/orders,100,0.0\n"
            "2026-09-02,/v1/orders,150,0.0\n"
            "2026-09-03,/v1/orders,220,0.0\n"  # range 120 -> no fire
            "2026-09-04,/v1/orders,271,0.0\n"  # window [150,220,271], range 121 -> fires
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            ["2026-09-04 4 /v1/orders p95_volatility > 120ms (3d)"],
        )

    def test_first_day_defined_when_previous_day_undefined(self) -> None:
        """First full window fires immediately if violated even though previous day was undefined."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 3,
                "max_avg_error_rate": 0.015,
            },
            {
                "id": "2",
                "endpoint": "/v1/api",
                "type": "p95_volatility",
                "window_days": 3,
                "max_range_ms": 100,
            },
            {
                "id": "3",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 3,
                "increase_pct": 25,
                "min_baseline_ms": 100,
            },
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.020\n"
            "2026-09-02,/v1/api,250,0.020\n"  # range so far 150, but incomplete
            "2026-09-03,/v1/api,100,0.020\n"  # 3d burn=0.020 & vol=150 both fire on day 3
            "2026-09-04,/v1/api,200,0.020\n"  # prior 3 mean=150 >= 100; 200 >= 187.5 -> spike fires
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-03 1 /v1/api error_budget_burn > 0.015 (3d)",
                "2026-09-03 2 /v1/api p95_volatility > 100ms (3d)",
                "2026-09-04 3 /v1/api pct_spike >= 25% (3d)",
            ],
        )

    def test_recovery_and_reentry_for_all_windowed_rules(self) -> None:
        """Windowed rules suppress steady repeats, reset on recovery, and re-fire on new episode."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 2,
                "max_avg_error_rate": 0.015,
            },
            {
                "id": "2",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 2,
                "increase_pct": 50,
                "min_baseline_ms": 100,
            },
            {
                "id": "3",
                "endpoint": "/v1/api",
                "type": "p95_volatility",
                "window_days": 2,
                "max_range_ms": 40,
            },
        ]
        # Manual trace:
        # 09-01: p95=100, err=0.020 -> incomplete
        # 09-02: p95=100, err=0.020 -> burn mean=0.020 (fires); vol=0
        # 09-03: p95=150, err=0.020 -> burn stays True; spike prior=100,150>=150 (fires); vol=50>40 (fires)
        # 09-04: p95=150, err=0.005 -> burn mean=0.0125 (recovers); spike prior=125,150<187.5 (recovers); vol=0 (recovers)
        # 09-05: p95=100, err=0.030 -> burn mean=0.0175 (re-fires); spike=F; vol=50>40 (re-fires)
        # 09-06: p95=100, err=0.000 -> burn mean=0.015 (recovers); spike=F; vol=0 (recovers)
        # 09-07: p95=150, err=0.000 -> spike prior=100,150>=150 (re-fires); vol=50>40 (re-fires)
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.020\n"
            "2026-09-02,/v1/api,100,0.020\n"
            "2026-09-03,/v1/api,150,0.020\n"
            "2026-09-04,/v1/api,150,0.005\n"
            "2026-09-05,/v1/api,100,0.030\n"
            "2026-09-06,/v1/api,100,0.000\n"
            "2026-09-07,/v1/api,150,0.000\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-02 1 /v1/api error_budget_burn > 0.015 (2d)",
                "2026-09-03 2 /v1/api pct_spike >= 50% (2d)",
                "2026-09-03 3 /v1/api p95_volatility > 40ms (2d)",
                "2026-09-05 1 /v1/api error_budget_burn > 0.015 (2d)",
                "2026-09-05 3 /v1/api p95_volatility > 40ms (2d)",
                "2026-09-07 2 /v1/api pct_spike >= 50% (2d)",
                "2026-09-07 3 /v1/api p95_volatility > 40ms (2d)",
            ],
        )

    def test_missing_calendar_dates_invalidate_rolling_windows(self) -> None:
        """Gaps break rolling windows so 3 non-consecutive rows cannot satisfy window_days=3."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 3,
                "max_avg_error_rate": 0.015,
            },
            {
                "id": "2",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 3,
                "increase_pct": 25,
                "min_baseline_ms": 100,
            },
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.03\n"
            "2026-09-02,/v1/api,100,0.03\n"
            "2026-09-03,/v1/api,100,0.01\n"  # 3d err avg = 0.07/3 > 0.015 -> fires 09-03
            # 2026-09-04 MISSING -> resets spike baseline and burn window
            "2026-09-05,/v1/api,300,0.03\n"  # neither rule has full window
            "2026-09-06,/v1/api,100,0.03\n"
            "2026-09-07,/v1/api,100,0.03\n"  # {05,06,07} full 3d window -> burn fires 09-07
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-03 1 /v1/api error_budget_burn > 0.015 (3d)",
                "2026-09-07 1 /v1/api error_budget_burn > 0.015 (3d)",
            ],
        )

    def test_large_date_gap_leap_day_and_year_transition(self) -> None:
        """Handles century-scale date gaps without spinning, plus leap days and Dec 31->Jan 1."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 2,
                "cooldown_days": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "1970-01-01,/v1/api,350,0.0\n"
            # 100-year gap! Must not iterate 36,525 empty calendar days.
            "2024-02-28,/v1/api,350,0.0\n"
            "2024-02-29,/v1/api,350,0.0\n"  # leap day consecutive with Feb 28 -> fires
            "2024-03-01,/v1/api,200,0.0\n"  # consecutive recovery across leap day
            "2025-12-31,/v1/api,350,0.0\n"
            "2026-01-01,/v1/api,350,0.0\n"  # year transition -> fires
            "2070-01-01,/v1/api,350,0.0\n"
            "2070-01-02,/v1/api,350,0.0\n"  # fires after huge gap
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2024-02-29 1 /v1/api sla_breach > 300ms (2d)",
                "2026-01-01 1 /v1/api sla_breach > 300ms (2d)",
                "2070-01-02 1 /v1/api sla_breach > 300ms (2d)",
            ],
        )

    def test_extremely_large_window_days_completes_safely(self) -> None:
        """window_days=10_000_000 must not pre-allocate giant buffers or raise MemoryError."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 10_000_000,
                "increase_pct": 10,
                "min_baseline_ms": 100,
            },
            {
                "id": "2",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 10_000_000,
                "max_avg_error_rate": 0.01,
            },
            {
                "id": "3",
                "endpoint": "/v1/api",
                "type": "p95_volatility",
                "window_days": 10_000_000,
                "max_range_ms": 10,
            },
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.5\n"
            "2026-09-02,/v1/api,500,0.5\n"
            "2026-09-03,/v1/api,900,0.5\n"
        )
        self.assertEqual(run_evaluate(csv_text, rules), [])

    def test_regression_volatility_calendar_gap_jan_1_2_4_5(self) -> None:
        """Window=2, limit=40, Jan 1=10, Jan 2=100, Jan 4=150, Jan 5=10 fires only Jan 2 and Jan 5."""
        rules = [
            {
                "id": "4",
                "endpoint": "/v1/orders",
                "type": "p95_volatility",
                "window_days": 2,
                "max_range_ms": 40,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-01-01,/v1/orders,10,0.0\n"
            "2026-01-02,/v1/orders,100,0.0\n"
            "2026-01-04,/v1/orders,150,0.0\n"
            "2026-01-05,/v1/orders,10,0.0\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-01-02 4 /v1/orders p95_volatility > 40ms (2d)",
                "2026-01-05 4 /v1/orders p95_volatility > 40ms (2d)",
            ],
        )


class TestAdversarialAndFormatting(unittest.TestCase):
    """Group 4: Decimal precision regressions, zero baseline, sorting, and BOM handling."""

    def test_regression_float_precision_error_budget_burn(self) -> None:
        """Detects IEEE-754 float bug where (0.1 + 0.1 + 0.1) / 3 == 0.10000000000000002 > 0.1."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 3,
                "max_avg_error_rate": 0.1,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.1\n"
            "2026-09-02,/v1/api,100,0.1\n"
            "2026-09-03,/v1/api,100,0.1\n"
        )
        self.assertEqual(run_evaluate(csv_text, rules), [])

    def test_regression_float_precision_pct_spike(self) -> None:
        """Detects IEEE-754 float bug where (129 - 100) / 100 * 100 == 28.999999999999996 < 29."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 3,
                "increase_pct": 29,
                "min_baseline_ms": 100,
            },
            {
                "id": "2",
                "endpoint": "/v1/repeat",
                "type": "pct_spike",
                "window_days": 3,
                "increase_pct": 50,
                "min_baseline_ms": 10,
            },
        ]
        # Second series checks repeating fraction 32/3 * 1.5 == 16.0 exactly via cross-multiplication
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.0\n"
            "2026-09-02,/v1/api,100,0.0\n"
            "2026-09-03,/v1/api,100,0.0\n"
            "2026-09-04,/v1/api,129,0.0\n"
            "2026-09-01,/v1/repeat,10,0.0\n"
            "2026-09-02,/v1/repeat,11,0.0\n"
            "2026-09-03,/v1/repeat,11,0.0\n"
            "2026-09-04,/v1/repeat,16,0.0\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-04 1 /v1/api pct_spike >= 29% (3d)",
                "2026-09-04 2 /v1/repeat pct_spike >= 50% (3d)",
            ],
        )

    def test_regression_zero_baseline_pct_spike_no_crash_no_false_fire(self) -> None:
        """Zero baseline must not raise ZeroDivisionError and must not false-fire 0 >= 0."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/zero-min",
                "type": "pct_spike",
                "window_days": 2,
                "increase_pct": 25,
                "min_baseline_ms": 0,
            },
            {
                "id": "2",
                "endpoint": "/v1/nonzero-min",
                "type": "pct_spike",
                "window_days": 2,
                "increase_pct": 25,
                "min_baseline_ms": 100,
            },
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/zero-min,0,0.0\n"
            "2026-09-02,/v1/zero-min,0,0.0\n"
            "2026-09-03,/v1/zero-min,0,0.0\n"
            "2026-09-04,/v1/zero-min,50,0.0\n"
            "2026-09-01,/v1/nonzero-min,0,0.0\n"
            "2026-09-02,/v1/nonzero-min,0,0.0\n"
            "2026-09-03,/v1/nonzero-min,500,0.0\n"
        )
        self.assertEqual(run_evaluate(csv_text, rules), [])

    def test_lexicographical_rule_id_sorting(self) -> None:
        """Rule IDs are strings and sort lexicographically ('1' < '10' < '2')."""
        rules = [
            {
                "id": "2",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            },
            {
                "id": "10",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            },
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            },
        ]
        csv_text = "date,endpoint,p95_ms,error_rate\n2026-09-05,/v1/api,200,0.0\n"
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-05 1 /v1/api sla_breach > 100ms (1d)",
                "2026-09-05 10 /v1/api sla_breach > 100ms (1d)",
                "2026-09-05 2 /v1/api sla_breach > 100ms (1d)",
            ],
        )

    def test_utf8_bom_handled_in_both_csv_and_json(self) -> None:
        """UTF-8 BOM (\\ufeff) in CSV and JSON files is parsed cleanly."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            }
        ]
        csv_text = "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,0.0\n"
        proc = run_cli(csv_text, json.dumps(rules), encoding="utf-8-sig")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(
            proc.stdout.strip(),
            "2026-09-01 1 /v1/api sla_breach > 100ms (1d)",
        )

    def test_output_formatting_strips_trailing_decimal_zeros(self) -> None:
        """Threshold values like 300.0 or 0.0150 format cleanly without .0 or scientific notation."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 300.0,
                "consecutive_days": 1,
                "cooldown_days": 0,
            },
            {
                "id": "2",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 1,
                "max_avg_error_rate": 0.0150,
            },
        ]
        csv_text = "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,350,0.02\n"
        self.assertEqual(
            run_evaluate(csv_text, rules),
            [
                "2026-09-01 1 /v1/api sla_breach > 300ms (1d)",
                "2026-09-01 2 /v1/api error_budget_burn > 0.015 (1d)",
            ],
        )

    def test_regression_high_precision_error_budget_burn_beyond_28_digits(self) -> None:
        """Exact rolling comparison detects 1e-29 margin above threshold 0.1."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "error_budget_burn",
                "window_days": 1,
                "max_avg_error_rate": 0.1,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.10000000000000000000000000001\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            ["2026-09-01 1 /v1/api error_budget_burn > 0.1 (1d)"],
        )

    def test_regression_high_precision_volatility_beyond_28_digits(self) -> None:
        """Exact subtraction detects 1.00000000000000000000000000001 - 0 > 1."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "p95_volatility",
                "window_days": 2,
                "max_range_ms": 1,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,0,0.0\n"
            "2026-09-02,/v1/api,1.00000000000000000000000000001,0.0\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            ["2026-09-02 1 /v1/api p95_volatility > 1ms (2d)"],
        )

    def test_regression_high_precision_pct_spike_just_below_threshold(self) -> None:
        """128.99999999999999999999999999 is strictly below 129 (29% over 100); must NOT fire."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 1,
                "increase_pct": 29,
                "min_baseline_ms": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,100,0.0\n"
            "2026-09-02,/v1/api,128.99999999999999999999999999,0.0\n"
        )
        self.assertEqual(run_evaluate(csv_text, rules), [])

    def test_regression_pct_spike_running_sum_no_cancellation_after_1e29(self) -> None:
        """Sliding sum must not lose +1 after 1e29 leaves the window (1e29, 1, 2)."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "pct_spike",
                "window_days": 1,
                "increase_pct": 100,
                "min_baseline_ms": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,1e29,0.0\n"
            "2026-09-02,/v1/api,1,0.0\n"
            "2026-09-03,/v1/api,2,0.0\n"
        )
        self.assertEqual(
            run_evaluate(csv_text, rules),
            ["2026-09-03 1 /v1/api pct_spike >= 100% (1d)"],
        )

    def test_numeric_scale_limit_boundary_accepted(self) -> None:
        """Values with nonzero |adjusted exponent| <= 100 (such as 9e100 and 1e-100) work cleanly."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 1e99,
                "consecutive_days": 1,
                "cooldown_days": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,9e100,1e-100\n"
        )
        result = run_evaluate(csv_text, rules)
        self.assertEqual(len(result), 1)
        self.assertIn("2026-09-01 1 /v1/api sla_breach > ", result[0])


class TestValidationAndCLI(unittest.TestCase):
    """Group 5: Duplicate rows, bad inputs, boolean-in-JSON trap, and fail-fast CLI."""

    def test_ambiguous_or_malformed_inputs_fail_before_output(self) -> None:
        telemetry = "date,endpoint,p95_ms,error_rate\n2026-01-01,/x,350,0\n"
        rules = (
            '[{"id":"a","type":"sla_breach","endpoint":"/x","max_ms":300,'
            '"consecutive_days":1,"cooldown_days":0}]'
        )
        cases = [
            (telemetry.replace("350", "3__50"), rules, "p95_ms"),
            (telemetry, rules.replace("300", '300,"max_ms":400'), "duplicate"),
            (telemetry, rules.replace('"a"', r'"a\u009b"'), "control"),
            (telemetry, "[" * 10000 + "]" * 10000, "JSON"),
        ]
        for csv_text, rules_text, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic):
                proc = run_cli(csv_text, rules_text)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertTrue(proc.stderr.startswith("Error:"), proc.stderr)
                self.assertIn(diagnostic, proc.stderr)
                self.assertNotIn("Traceback", proc.stderr)

    def test_exact_duplicate_rows_deduplicated(self) -> None:
        """Identical duplicate rows collapse to one record (must not double-count streak)."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 2,
                "cooldown_days": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,350,0.005\n"
            "2026-09-01,/v1/api,350,0.0050\n"
        )
        self.assertEqual(run_evaluate(csv_text, rules), [])

    def test_conflicting_duplicate_rows_fail_fast_with_no_partial_output(self) -> None:
        """Conflicting values for same (date, endpoint) fail loudly before printing anything."""
        rules = [
            {
                "id": "1",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            }
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-01,/v1/api,350,0.01\n"
            "2026-09-02,/v1/api,350,0.01\n"
            "2026-09-02,/v1/api,360,0.01\n"
        )
        proc = run_cli(csv_text, json.dumps(rules))
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertIn("duplicate", proc.stderr.lower())

    def test_invalid_telemetry_values_fail_fast_before_output(self) -> None:
        """Non-finite numbers, bad dates, out-of-range values, and bad columns fail with zero stdout."""
        valid_rules = json.dumps(
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 100,
                    "consecutive_days": 1,
                    "cooldown_days": 0,
                }
            ]
        )
        bad_csv_cases = [
            "date,endpoint,p95_ms\n2026-09-01,/v1/api,200\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,NaN,0.01\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,inf,0.01\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,-inf\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,-1,0.01\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,-0.01\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,1.01\n",
            "date,endpoint,p95_ms,error_rate\n2026-02-29,/v1/api,200,0.01\n",  # 2026 not leap year
            "date,endpoint,p95_ms,error_rate\n09/01/2026,/v1/api,200,0.01\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,,200,0.01\n",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,0.01,extra\n",
            # Earlier valid alert row followed by invalid row -> must not emit partial output
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,500,0.01\n2026-09-02,/v1/api,bad,0.01\n",
        ]
        for bad_csv in bad_csv_cases:
            with self.subTest(bad_csv=bad_csv):
                proc = run_cli(bad_csv, valid_rules)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertNotEqual(proc.stderr.strip(), "")

    def test_invalid_rules_config_and_boolean_numeric_trap(self) -> None:
        """Duplicate rule IDs, unknown types, non-positive windows, and JSON booleans fail fast."""
        valid_csv = "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,500,0.5\n"
        bad_rule_cases = [
            {"id": "1"},  # not a list
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 100,
                    "consecutive_days": 1,
                    "cooldown_days": 0,
                },
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 200,
                    "consecutive_days": 1,
                    "cooldown_days": 0,
                },
            ],  # duplicate rule id
            [{"id": "1", "endpoint": "/v1/api", "type": "unknown_rule"}],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "pct_spike",
                    "window_days": True,  # Python bool is subclass of int!
                    "increase_pct": 25,
                    "min_baseline_ms": 100,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": False,  # Python bool is subclass of int!
                    "consecutive_days": 1,
                    "cooldown_days": 0,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "error_budget_burn",
                    "window_days": 0,
                    "max_avg_error_rate": 0.01,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 100,
                    "consecutive_days": 1,
                    "cooldown_days": -1,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "error_budget_burn",
                    "window_days": 2.5,  # non-integer window_days
                    "max_avg_error_rate": 0.01,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "error_budget_burn",
                    "window_days": 2,
                    "max_avg_error_rate": 1.2,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "pct_spike",
                    "window_days": 2,
                    "increase_pct": -10,
                    "min_baseline_ms": 100,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "p95_volatility",
                    "window_days": 2,
                    "max_range_ms": -5,
                }
            ],
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 100,
                    "consecutive_days": 0,
                    "cooldown_days": 0,
                }
            ],
            [
                {
                    "id": "",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 100,
                    "consecutive_days": 1,
                    "cooldown_days": 0,
                }
            ],
        ]
        for bad_rules in bad_rule_cases:
            with self.subTest(bad_rules=bad_rules):
                proc = run_cli(valid_csv, json.dumps(bad_rules))
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertNotEqual(proc.stderr.strip(), "")

    def test_cli_wrong_arg_count_and_missing_file(self) -> None:
        """Missing args or missing file paths return non-zero exit code and stderr message."""
        bad_args = subprocess.run(
            [sys.executable, str(CLI_SCRIPT)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(bad_args.returncode, 0)
        self.assertEqual(bad_args.stdout, "")
        self.assertNotEqual(bad_args.stderr.strip(), "")

        missing_file = subprocess.run(
            [sys.executable, str(CLI_SCRIPT), "does_not_exist.csv", "missing.json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertNotEqual(missing_file.returncode, 0)
        self.assertEqual(missing_file.stdout, "")
        self.assertNotEqual(missing_file.stderr.strip(), "")

    def test_non_utf8_bytes_and_json_nan_constant_fail_fast(self) -> None:
        """Invalid UTF-8 files and JSON NaN/Infinity tokens exit non-zero with zero stdout."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            bad_bytes_csv = tmp_dir / "bad.csv"
            valid_rules = tmp_dir / "rules.json"
            bad_bytes_csv.write_bytes(b"\xff\xfe\x00\x00")
            valid_rules.write_text("[]", encoding="utf-8")

            proc_bytes = subprocess.run(
                [sys.executable, str(CLI_SCRIPT), str(bad_bytes_csv), str(valid_rules)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_bytes.returncode, 0)
            self.assertEqual(proc_bytes.stdout, "")
            self.assertNotEqual(proc_bytes.stderr.strip(), "")

        proc_nan = run_cli(
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,100,0.01\n",
            '[{"id":"1","endpoint":"/v1/api","type":"sla_breach","max_ms":NaN,"consecutive_days":1,"cooldown_days":0}]',
        )
        self.assertNotEqual(proc_nan.returncode, 0)
        self.assertEqual(proc_nan.stdout, "")
        self.assertNotEqual(proc_nan.stderr.strip(), "")

    def test_extreme_numeric_inputs_rejected_cleanly_without_traceback(self) -> None:
        """Inputs exceeding documented numeric scale limits (1e101, 1e1000000) fail cleanly."""
        valid_rules = json.dumps(
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 100,
                    "consecutive_days": 1,
                    "cooldown_days": 0,
                }
            ]
        )
        for token in ("1e101", "1e1000000", "1e-101"):
            with self.subTest(csv_token=token):
                proc = run_cli(
                    f"date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,{token},0.01\n",
                    valid_rules,
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn("Traceback", proc.stderr)
                self.assertNotEqual(proc.stderr.strip(), "")

            with self.subTest(json_token=token):
                proc = run_cli(
                    "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,0.01\n",
                    f'[{{"id":"1","endpoint":"/v1/api","type":"sla_breach","max_ms":{token},"consecutive_days":1,"cooldown_days":0}}]',
                )
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn("Traceback", proc.stderr)
                self.assertNotEqual(proc.stderr.strip(), "")

    def test_cli_malformed_csv_quoting_and_oversized_field_rejected_cleanly(self) -> None:
        """Unclosed CSV quotes, invalid quoting, and oversized CSV fields fail without traceback."""
        valid_rules = json.dumps(
            [
                {
                    "id": "1",
                    "endpoint": "/v1/api",
                    "type": "sla_breach",
                    "max_ms": 100,
                    "consecutive_days": 1,
                    "cooldown_days": 0,
                }
            ]
        )
        bad_csv_cases = [
            'date,endpoint,p95_ms,error_rate\n2026-09-01,"/v1/api,200,0.01\n',
            'date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,"0.01\n',
            'date,endpoint,p95_ms,error_rate\n2026-09-01,"/v1/api"extra,200,0.01\n',
            f"date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/{'a' * 200_000},200,0.01\n",
        ]
        for idx, bad_csv in enumerate(bad_csv_cases):
            with self.subTest(case=idx):
                proc = run_cli(bad_csv, valid_rules)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn("Traceback", proc.stderr)
                self.assertNotEqual(proc.stderr.strip(), "")

    def test_cli_rule_id_and_endpoint_newlines_and_lone_surrogate_fail_before_output(self) -> None:
        """Newlines or lone surrogates (\\ud800) after a valid alert rule produce empty stdout and no traceback."""
        csv_text = "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,500,0.01\n"
        valid_rule_prefix = (
            '{"id":"1","endpoint":"/v1/api","type":"sla_breach",'
            '"max_ms":100,"consecutive_days":1,"cooldown_days":0}'
        )
        bad_rule_arrays = [
            f'[{valid_rule_prefix},{{"id":"2\\nFAKE","endpoint":"/v1/api","type":"sla_breach","max_ms":100,"consecutive_days":1,"cooldown_days":0}}]',
            f'[{valid_rule_prefix},{{"id":"2","endpoint":"/v1/api\\nFAKE","type":"sla_breach","max_ms":100,"consecutive_days":1,"cooldown_days":0}}]',
            f'[{valid_rule_prefix},{{"id":"\\ud800","endpoint":"/v1/api","type":"sla_breach","max_ms":100,"consecutive_days":1,"cooldown_days":0}}]',
            f'[{valid_rule_prefix},{{"id":"2","endpoint":"/v1/\\ud800","type":"sla_breach","max_ms":100,"consecutive_days":1,"cooldown_days":0}}]',
        ]
        for idx, rules_json in enumerate(bad_rule_arrays):
            with self.subTest(case=idx):
                proc = run_cli(csv_text, rules_json)
                self.assertNotEqual(proc.returncode, 0)
                self.assertEqual(proc.stdout, "")
                self.assertNotIn("Traceback", proc.stderr)
                self.assertNotEqual(proc.stderr.strip(), "")

    def test_json_decimal_exponent_overflow_rejected_cleanly(self) -> None:
        """JSON float overflowing Decimal exponent (max_ms: 1e99999999999999999999) exits cleanly."""
        proc = run_cli(
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,0.01\n",
            '[{"id":"1","endpoint":"/v1/api","type":"sla_breach","max_ms":1e99999999999999999999,"consecutive_days":1,"cooldown_days":0}]',
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("Traceback", proc.stderr)
        self.assertNotEqual(proc.stderr.strip(), "")

    def test_cli_unicode_rule_id_outputs_utf8_under_cp1252_stdout(self) -> None:
        """Valid Unicode rule IDs emit valid UTF-8 even when PYTHONIOENCODING=cp1252."""
        csv_text = "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/api,200,0.01\n"
        rules = [
            {
                "id": "東京",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            },
            {
                "id": "a",
                "endpoint": "/v1/api",
                "type": "sla_breach",
                "max_ms": 100,
                "consecutive_days": 1,
                "cooldown_days": 0,
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_path = tmp_dir / "telemetry.csv"
            rules_path = tmp_dir / "rules.json"
            csv_path.write_text(csv_text, encoding="utf-8")
            rules_path.write_text(
                json.dumps(rules, ensure_ascii=False), encoding="utf-8"
            )
            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "cp1252"
            proc = subprocess.run(
                [sys.executable, str(CLI_SCRIPT), str(csv_path), str(rules_path)],
                capture_output=True,
                env=env,
                check=False,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(
            proc.stdout.decode("utf-8").splitlines(),
            [
                "2026-09-01 a /v1/api sla_breach > 100ms (1d)",
                "2026-09-01 東京 /v1/api sla_breach > 100ms (1d)",
            ],
        )


class TestMetamorphicProperties(unittest.TestCase):
    """Group 6: Metamorphic invariants (permutation, causality, endpoint & rule isolation)."""

    BASE_ROWS = [
        "2026-09-01,/v1/payments,180,0.004",
        "2026-09-02,/v1/payments,310,0.006",
        "2026-09-03,/v1/payments,325,0.008",
        "2026-09-04,/v1/payments,250,0.020",
        "2026-09-05,/v1/payments,250,0.020",
        "2026-09-06,/v1/payments,250,0.020",
        "2026-09-07,/v1/payments,250,0.034",
        "2026-09-01,/v1/orders,240,0.012",
        "2026-09-02,/v1/orders,200,0.012",
        "2026-09-03,/v1/orders,200,0.012",
        "2026-09-04,/v1/orders,180,0.012",
        "2026-09-05,/v1/orders,180,0.012",
        "2026-09-06,/v1/orders,250,0.012",
        "2026-09-07,/v1/orders,280,0.012",
        "2026-09-08,/v1/orders,280,0.012",
        "2026-09-09,/v1/orders,159,0.012",
    ]

    def test_metamorphic_csv_and_rule_permutation_invariance(self) -> None:
        """Shuffling telemetry CSV rows and rules JSON order produces identical alerts."""
        header = "date,endpoint,p95_ms,error_rate\n"
        baseline = run_evaluate(header + "\n".join(self.BASE_ROWS) + "\n", PDF_RULES)
        rng = random.Random(42)
        for _ in range(10):
            shuffled_rows = list(self.BASE_ROWS)
            shuffled_rules = list(PDF_RULES)
            rng.shuffle(shuffled_rows)
            rng.shuffle(shuffled_rules)
            result = run_evaluate(header + "\n".join(shuffled_rows) + "\n", shuffled_rules)
            self.assertEqual(result, baseline)

    def test_metamorphic_appending_future_telemetry_preserves_history(self) -> None:
        """Appending future dates (> 2026-09-09) never alters historical alerts <= 2026-09-09."""
        header = "date,endpoint,p95_ms,error_rate\n"
        prefix_alerts = run_evaluate(header + "\n".join(self.BASE_ROWS) + "\n", PDF_RULES)
        future_rows = self.BASE_ROWS + [
            "2026-09-10,/v1/payments,999,0.900",
            "2026-09-11,/v1/payments,999,0.900",
            "2026-09-10,/v1/orders,999,0.900",
            "2026-09-11,/v1/orders,50,0.000",
        ]
        extended_alerts = run_evaluate(header + "\n".join(future_rows) + "\n", PDF_RULES)
        historical_slice = [line for line in extended_alerts if line[:10] <= "2026-09-09"]
        self.assertEqual(historical_slice, prefix_alerts)

    def test_metamorphic_independent_endpoint_state(self) -> None:
        """Adding chaotic telemetry for /v1/unrelated does not alter /v1/payments alerts."""
        header = "date,endpoint,p95_ms,error_rate\n"
        pay_rules = [r for r in PDF_RULES if r["endpoint"] == "/v1/payments"]
        pay_only_rows = [row for row in self.BASE_ROWS if "/v1/payments" in row]
        baseline = run_evaluate(header + "\n".join(pay_only_rows) + "\n", pay_rules)

        extra_rows = pay_only_rows + [
            "2026-09-01,/v1/unrelated,9999,0.99",
            "2026-09-02,/v1/unrelated,9999,0.99",
            "2026-09-03,/v1/unrelated,1,0.0",
        ]
        with_unrelated = run_evaluate(header + "\n".join(extra_rows) + "\n", pay_rules)
        self.assertEqual(with_unrelated, baseline)

    def test_metamorphic_independent_rule_state(self) -> None:
        """Combined rules on the same endpoint equal the sorted union of isolated single-rule runs."""
        same_endpoint_rules = [
            {
                "id": "a",
                "endpoint": "/v1/payments",
                "type": "sla_breach",
                "max_ms": 240,
                "consecutive_days": 2,
                "cooldown_days": 1,
            },
            {
                "id": "b",
                "endpoint": "/v1/payments",
                "type": "sla_breach",
                "max_ms": 300,
                "consecutive_days": 2,
                "cooldown_days": 3,
            },
            {
                "id": "c",
                "endpoint": "/v1/payments",
                "type": "error_budget_burn",
                "window_days": 3,
                "max_avg_error_rate": 0.015,
            },
        ]
        csv_text = (
            "date,endpoint,p95_ms,error_rate\n"
            + "\n".join(r for r in self.BASE_ROWS if "/v1/payments" in r)
            + "\n"
        )
        combined = run_evaluate(csv_text, same_endpoint_rules)

        union_alerts: list[str] = []
        for single_rule in same_endpoint_rules:
            union_alerts.extend(run_evaluate(csv_text, [single_rule]))
        union_alerts.sort(key=lambda line: (line.split(" ")[0], line.split(" ")[1]))
        self.assertEqual(combined, union_alerts)


if __name__ == "__main__":
    unittest.main()
