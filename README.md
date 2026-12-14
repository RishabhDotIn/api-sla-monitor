# API Latency SLA Monitor

This Python tool reads daily API measurements from a CSV file and alert rules from JSON. It prints one line per alert, sorted by date and then by rule ID as text (`1`, `10`, `2`). Quiet days produce no output.

## Run it

Use Python 3 (tested with 3.13.15). No extra packages are needed. From the project folder, run the monitor with the included inputs, then run the tests.

```text
python alerts.py telemetry.csv rules.json
python -m unittest discover -v
```

The included telemetry adds synthetic rows to the four sample rows in the brief so all four alerts can fire. To use your own inputs, pass their CSV and JSON paths in that order.

## How the rules work

The monitor sorts each endpoint's records by date. Each rule keeps its own history. A missing day breaks a streak or window. The next recorded day starts a new one.

- **SLA breach** fires when latency stays above the limit for the required consecutive days and enough days have passed since the last alert. A gap preserves the last alert date. If a breach starts during cooldown, it stays silent until recovery and a new breach.
- **Percentage spike** compares today's latency with the average of the previous days, excluding today. Both the minimum average and the required percentage increase count at equality. A zero average is skipped.
- **Error budget burn** fires when the average error rate exceeds the limit.
- **P95 volatility** fires when the difference between the highest and lowest daily p95 latency exceeds the limit.

Burn and volatility include today. All three window rules need a full window and fire once per episode.

## How I used AI

I asked ChatGPT to clarify assumptions, Antigravity to write tests before implementing the CLI, and Codex to calculate expected results independently and check edge cases. The assistants ran the tests and checked the CLI output with the included inputs.

**One mistake and its fix.** The first AI implementation used Python's default 28-digit decimal arithmetic. With a one-day spike window and readings of `1e29`, `1`, and `2`, the rolling sum lost the `1` through rounding. The monitor missed the increase from 1 to 2 on day three. The revised code reads decimals with `Decimal` and calculates with exact `Fraction` values. A regression test checks that the 100% spike fires.

To limit memory use, measurements and thresholds allow 100 coefficient digits, a stored decimal exponent from −200 to 200, and a scientific notation exponent from −100 to 100 for nonzero values.
