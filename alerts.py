"""API Latency SLA Monitor CLI.

Reads daily API telemetry from a CSV file and SLA rules from a JSON file,
then prints fired alerts sorted by date and rule ID (lexicographically).
Uses only Python's standard library.
"""

from __future__ import annotations

import csv
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json
import sys
from typing import Any


EXPECTED_CSV_HEADER = ["date", "endpoint", "p95_ms", "error_rate"]
VALID_RULE_TYPES = frozenset(
    {"sla_breach", "pct_spike", "error_budget_burn", "p95_volatility"}
)

# Documented numeric bounds for exact Fraction math: nonzero |adjusted exponent| <= 100,
# parsed coefficient length <= 100 digits, and raw Decimal exponent within +/-200.
MAX_ABS_EXPONENT = 100
MAX_SIGNIFICANT_DIGITS = 100


class InputValidationError(ValueError):
    """Raised when telemetry CSV or rules JSON fails schema/value validation."""


@dataclass(frozen=True)
class TelemetryRecord:
    """Validated daily telemetry metrics for one endpoint."""

    day: date
    endpoint: str
    p95_ms: Fraction
    error_rate: Fraction


@dataclass(frozen=True)
class FiredAlert:
    """One fired SLA alert ready for sorting and printing."""

    day: date
    rule_id: str
    line: str


def format_decimal(value: Decimal) -> str:
    """Format a bounded Decimal cleanly without scientific notation or trailing '.0'."""
    if value == 0:
        return "0"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _validate_safe_text(value: str, label: str) -> str:
    """Reject empty strings, line breaks/control chars, and lone Unicode surrogates."""
    if value.strip() == "":
        raise InputValidationError(f"{label} must not be empty.")
    if any(
        ord(ch) < 32 or 127 <= ord(ch) <= 159 or ch in ("\u2028", "\u2029")
        for ch in value
    ):
        raise InputValidationError(
            f"{label} contains forbidden line break or control character ({value!r})."
        )
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise InputValidationError(
            f"{label} contains invalid Unicode character ({value!r})."
        ) from exc
    return value


def _validate_bounded_decimal(value: Decimal, label: str) -> Decimal:
    """Ensure Decimal is finite and within documented scale and digit limits."""
    if not value.is_finite():
        raise InputValidationError(f"{label} must be finite, got {value!r}.")

    tup = value.as_tuple()
    if len(tup.digits) > MAX_SIGNIFICANT_DIGITS:
        raise InputValidationError(
            f"{label} exceeds maximum of {MAX_SIGNIFICANT_DIGITS} significant digits."
        )

    exp_limit = MAX_ABS_EXPONENT + MAX_SIGNIFICANT_DIGITS
    if isinstance(tup.exponent, int) and abs(tup.exponent) > exp_limit:
        raise InputValidationError(
            f"{label} raw decimal exponent exceeds documented limit (+/-{exp_limit})."
        )

    if value != 0 and abs(value.adjusted()) > MAX_ABS_EXPONENT:
        raise InputValidationError(
            f"{label} exceeds documented scale limit (nonzero |adjusted exponent| <= {MAX_ABS_EXPONENT})."
        )

    return Decimal(0) if value == 0 else value


def _parse_iso_date(raw: str, row_num: int) -> date:
    """Parse strict ASCII YYYY-MM-DD calendar date."""
    if not raw.isascii() or len(raw) != 10 or raw[4] != "-" or raw[7] != "-":
        raise InputValidationError(
            f"Telemetry row {row_num}: invalid date {raw!r}; expected YYYY-MM-DD."
        )
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise InputValidationError(
            f"Telemetry row {row_num}: invalid calendar date {raw!r}."
        ) from exc


def _parse_csv_fraction(
    raw: str,
    field_name: str,
    row_num: int,
    *,
    min_value: Fraction,
    max_value: Fraction | None = None,
) -> Fraction:
    """Parse a finite, bounded CSV numeric field into an exact Fraction."""
    if raw == "" or raw != raw.strip():
        raise InputValidationError(
            f"Telemetry row {row_num}: missing or malformed whitespace in '{field_name}' ({raw!r})."
        )
    # Decimal silently removes underscores, even in malformed tokens like 3__50.
    if "_" in raw:
        raise InputValidationError(
            f"Telemetry row {row_num}: underscores are invalid in '{field_name}'."
        )
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise InputValidationError(
            f"Telemetry row {row_num}: invalid number {raw!r} for '{field_name}'."
        ) from exc

    dec = _validate_bounded_decimal(dec, f"Telemetry row {row_num} '{field_name}'")
    exact = Fraction(dec)
    if exact < min_value:
        raise InputValidationError(
            f"Telemetry row {row_num}: '{field_name}' must be >= {min_value}, got {raw!r}."
        )
    if max_value is not None and exact > max_value:
        raise InputValidationError(
            f"Telemetry row {row_num}: '{field_name}' must be <= {max_value}, got {raw!r}."
        )
    return exact


def load_telemetry(csv_path: str) -> dict[str, list[TelemetryRecord]]:
    """Read, validate, deduplicate, and date-sort telemetry grouped by endpoint."""
    seen: dict[tuple[date, str], TelemetryRecord] = {}
    grouped: dict[str, list[TelemetryRecord]] = defaultdict(list)

    try:
        with open(csv_path, mode="r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            header = next(reader, None)
            if header is None:
                raise InputValidationError(
                    "Telemetry CSV is empty; missing header row."
                )
            if header != EXPECTED_CSV_HEADER:
                raise InputValidationError(
                    f"Invalid CSV header {header!r}; expected {EXPECTED_CSV_HEADER!r}."
                )

            for line_num, row in enumerate(reader, start=2):
                if len(row) != 4:
                    raise InputValidationError(
                        f"Telemetry row {line_num}: expected 4 columns, got {len(row)}."
                    )
                date_str, endpoint, p95_str, err_str = row
                endpoint = _validate_safe_text(
                    endpoint, f"Telemetry row {line_num} 'endpoint'"
                )
                day = _parse_iso_date(date_str, line_num)
                p95_ms = _parse_csv_fraction(
                    p95_str, "p95_ms", line_num, min_value=Fraction(0)
                )
                error_rate = _parse_csv_fraction(
                    err_str,
                    "error_rate",
                    line_num,
                    min_value=Fraction(0),
                    max_value=Fraction(1),
                )
                record = TelemetryRecord(
                    day=day, endpoint=endpoint, p95_ms=p95_ms, error_rate=error_rate
                )

                key = (day, endpoint)
                existing = seen.get(key)
                if existing is not None:
                    if (
                        existing.p95_ms != record.p95_ms
                        or existing.error_rate != record.error_rate
                    ):
                        raise InputValidationError(
                            f"Telemetry row {line_num}: conflicting duplicate for ({date_str!r}, {endpoint!r})."
                        )
                    continue

                seen[key] = record
                grouped[endpoint].append(record)
    except csv.Error as exc:
        raise InputValidationError(f"Malformed CSV input: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise InputValidationError(
            f"Telemetry CSV is not valid UTF-8 text: {exc}"
        ) from exc

    for records in grouped.values():
        records.sort(key=lambda rec: rec.day)

    return dict(grouped)


def _require_safe_str(rule: dict[str, Any], key: str, index: int) -> str:
    """Validate that a required rule field is a non-empty safe single-line UTF-8 string."""
    if key not in rule:
        raise InputValidationError(f"Rule #{index}: missing required field '{key}'.")
    value = rule[key]
    if not isinstance(value, str):
        raise InputValidationError(
            f"Rule #{index}: '{key}' must be a string, got {type(value).__name__}."
        )
    return _validate_safe_text(value, f"Rule #{index} '{key}'")


def _require_int(rule: dict[str, Any], key: str, index: int, *, min_value: int) -> int:
    """Validate an integer rule field, explicitly rejecting booleans."""
    if key not in rule:
        raise InputValidationError(f"Rule #{index}: missing required field '{key}'.")
    value = rule[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise InputValidationError(
            f"Rule #{index}: '{key}' must be an integer, got {type(value).__name__}."
        )
    if value < min_value:
        raise InputValidationError(
            f"Rule #{index}: '{key}' must be >= {min_value}, got {value}."
        )
    return value


def _require_number(
    rule: dict[str, Any],
    key: str,
    index: int,
    *,
    min_value: Fraction = Fraction(0),
    max_value: Fraction | None = None,
) -> tuple[Fraction, str]:
    """Validate a bounded numeric rule field, returning (exact Fraction, display string)."""
    if key not in rule:
        raise InputValidationError(f"Rule #{index}: missing required field '{key}'.")
    value = rule[key]
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        raise InputValidationError(
            f"Rule #{index}: '{key}' must be numeric, got {type(value).__name__}."
        )
    dec = _validate_bounded_decimal(Decimal(value), f"Rule #{index} '{key}'")
    exact = Fraction(dec)
    if exact < min_value:
        raise InputValidationError(
            f"Rule #{index}: '{key}' must be >= {min_value}, got {dec}."
        )
    if max_value is not None and exact > max_value:
        raise InputValidationError(
            f"Rule #{index}: '{key}' must be <= {max_value}, got {dec}."
        )
    return exact, format_decimal(dec)


def _reject_json_constant(token: str) -> Any:
    """Reject non-standard JSON constants like NaN or Infinity."""
    raise InputValidationError(
        f"Invalid non-finite JSON constant {token!r} in rules file."
    )


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """Check keys before the JSON decoder can overwrite an earlier value."""
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise InputValidationError(f"duplicate JSON field {key!r}.")
        obj[key] = value
    return obj


def load_rules(rules_path: str) -> list[dict[str, Any]]:
    """Read and validate SLA rules from a JSON file."""
    try:
        with open(rules_path, mode="r", encoding="utf-8-sig") as handle:
            try:
                raw_rules = json.load(
                    handle,
                    parse_float=Decimal,
                    parse_constant=_reject_json_constant,
                    object_pairs_hook=_unique_json_object,
                )
            except RecursionError as exc:
                raise InputValidationError("Rules JSON nesting is too deep.") from exc
            except (ValueError, InvalidOperation) as exc:
                raise InputValidationError(f"Invalid rules JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise InputValidationError(
            f"Rules JSON is not valid UTF-8 text: {exc}"
        ) from exc

    if not isinstance(raw_rules, list):
        raise InputValidationError("Rules JSON root must be a list of rule objects.")

    validated: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for index, raw_rule in enumerate(raw_rules, start=1):
        if not isinstance(raw_rule, dict):
            raise InputValidationError(f"Rule #{index}: rule entry must be an object.")

        rule_id = _require_safe_str(raw_rule, "id", index)
        if rule_id in seen_ids:
            raise InputValidationError(
                f"Rule #{index}: duplicate rule id {rule_id!r}."
            )
        seen_ids.add(rule_id)

        endpoint = _require_safe_str(raw_rule, "endpoint", index)
        rule_type = _require_safe_str(raw_rule, "type", index)
        if rule_type not in VALID_RULE_TYPES:
            raise InputValidationError(
                f"Rule #{index}: unknown rule type {rule_type!r}."
            )

        parsed: dict[str, Any] = {
            "id": rule_id,
            "endpoint": endpoint,
            "type": rule_type,
        }

        if rule_type == "sla_breach":
            max_ms, max_ms_text = _require_number(raw_rule, "max_ms", index)
            parsed["max_ms"] = max_ms
            parsed["max_ms_text"] = max_ms_text
            parsed["consecutive_days"] = _require_int(
                raw_rule, "consecutive_days", index, min_value=1
            )
            parsed["cooldown_days"] = _require_int(
                raw_rule, "cooldown_days", index, min_value=0
            )
        elif rule_type == "pct_spike":
            parsed["window_days"] = _require_int(
                raw_rule, "window_days", index, min_value=1
            )
            increase_pct, increase_pct_text = _require_number(
                raw_rule, "increase_pct", index
            )
            parsed["increase_pct"] = increase_pct
            parsed["increase_pct_text"] = increase_pct_text
            min_baseline_ms, _ = _require_number(raw_rule, "min_baseline_ms", index)
            parsed["min_baseline_ms"] = min_baseline_ms
        elif rule_type == "error_budget_burn":
            parsed["window_days"] = _require_int(
                raw_rule, "window_days", index, min_value=1
            )
            max_err, max_err_text = _require_number(
                raw_rule,
                "max_avg_error_rate",
                index,
                min_value=Fraction(0),
                max_value=Fraction(1),
            )
            parsed["max_avg_error_rate"] = max_err
            parsed["max_avg_error_rate_text"] = max_err_text
        elif rule_type == "p95_volatility":
            parsed["window_days"] = _require_int(
                raw_rule, "window_days", index, min_value=1
            )
            max_range, max_range_text = _require_number(
                raw_rule, "max_range_ms", index
            )
            parsed["max_range_ms"] = max_range
            parsed["max_range_ms_text"] = max_range_text

        validated.append(parsed)

    return validated


def _make_alert(day: date, rule: dict[str, Any], detail: str) -> FiredAlert:
    """Build a formatted FiredAlert line."""
    line = f"{day.isoformat()} {rule['id']} {rule['endpoint']} {detail}"
    return FiredAlert(day=day, rule_id=rule["id"], line=line)


def evaluate_sla_breach(
    records: list[TelemetryRecord], rule: dict[str, Any]
) -> list[FiredAlert]:
    """Evaluate `sla_breach` over sorted telemetry records for one endpoint."""
    max_ms: Fraction = rule["max_ms"]
    consecutive_days: int = rule["consecutive_days"]
    cooldown_days: int = rule["cooldown_days"]
    detail = f"sla_breach > {rule['max_ms_text']}ms ({consecutive_days}d)"

    streak = 0
    prev_in_breach = False
    prev_day: date | None = None
    last_fired_day: date | None = None
    alerts: list[FiredAlert] = []

    for rec in records:
        # Step 1: Reset historical streak state if calendar days are not consecutive.
        if prev_day is not None and (rec.day - prev_day).days > 1:
            streak = 0
            prev_in_breach = False

        # Step 2: Independently evaluate today's latency after any gap reset.
        if rec.p95_ms > max_ms:
            streak += 1
        else:
            streak = 0

        in_breach = streak >= consecutive_days
        cooldown_elapsed = (
            last_fired_day is None or (rec.day - last_fired_day).days >= cooldown_days
        )

        # Fire only when entering breach (not already in breach yesterday) and off cooldown.
        if in_breach and not prev_in_breach and cooldown_elapsed:
            alerts.append(_make_alert(rec.day, rule, detail))
            last_fired_day = rec.day

        prev_in_breach = in_breach
        prev_day = rec.day

    return alerts


def evaluate_pct_spike(
    records: list[TelemetryRecord], rule: dict[str, Any]
) -> list[FiredAlert]:
    """Evaluate `pct_spike` over trailing `window_days` excluding today."""
    window_days: int = rule["window_days"]
    increase_pct: Fraction = rule["increase_pct"]
    min_baseline_ms: Fraction = rule["min_baseline_ms"]
    detail = f"pct_spike >= {rule['increase_pct_text']}% ({window_days}d)"

    min_sum = min_baseline_ms * window_days
    pct_factor = Fraction(100) + increase_pct

    window: deque[Fraction] = deque()
    window_sum = Fraction(0)
    prev_state: bool | None = None
    prev_day: date | None = None
    alerts: list[FiredAlert] = []

    for rec in records:
        if prev_day is not None and (rec.day - prev_day).days > 1:
            window.clear()
            window_sum = Fraction(0)
            prev_state = None

        if len(window) == window_days:
            if window_sum > 0 and window_sum >= min_sum:
                state = (
                    Fraction(100) * window_days * rec.p95_ms >= window_sum * pct_factor
                )
            else:
                state = False

            if state and prev_state is not True:
                alerts.append(_make_alert(rec.day, rule, detail))
            prev_state = state
        else:
            prev_state = None

        window.append(rec.p95_ms)
        window_sum += rec.p95_ms
        if len(window) > window_days:
            window_sum -= window.popleft()
        prev_day = rec.day

    return alerts


def evaluate_error_budget_burn(
    records: list[TelemetryRecord], rule: dict[str, Any]
) -> list[FiredAlert]:
    """Evaluate `error_budget_burn` over trailing `window_days` inclusive of today."""
    window_days: int = rule["window_days"]
    max_avg_error_rate: Fraction = rule["max_avg_error_rate"]
    detail = (
        f"error_budget_burn > {rule['max_avg_error_rate_text']} ({window_days}d)"
    )
    max_sum = max_avg_error_rate * window_days

    window: deque[Fraction] = deque()
    window_sum = Fraction(0)
    prev_state: bool | None = None
    prev_day: date | None = None
    alerts: list[FiredAlert] = []

    for rec in records:
        if prev_day is not None and (rec.day - prev_day).days > 1:
            window.clear()
            window_sum = Fraction(0)
            prev_state = None

        window.append(rec.error_rate)
        window_sum += rec.error_rate
        if len(window) > window_days:
            window_sum -= window.popleft()

        if len(window) == window_days:
            state = window_sum > max_sum
            if state and prev_state is not True:
                alerts.append(_make_alert(rec.day, rule, detail))
            prev_state = state
        else:
            prev_state = None

        prev_day = rec.day

    return alerts


def evaluate_p95_volatility(
    records: list[TelemetryRecord], rule: dict[str, Any]
) -> list[FiredAlert]:
    """Evaluate `p95_volatility` over trailing `window_days` inclusive of today."""
    window_days: int = rule["window_days"]
    max_range_ms: Fraction = rule["max_range_ms"]
    detail = f"p95_volatility > {rule['max_range_ms_text']}ms ({window_days}d)"

    window: deque[Fraction] = deque()
    prev_state: bool | None = None
    prev_day: date | None = None
    alerts: list[FiredAlert] = []

    for rec in records:
        if prev_day is not None and (rec.day - prev_day).days > 1:
            window.clear()
            prev_state = None

        window.append(rec.p95_ms)
        if len(window) > window_days:
            window.popleft()

        if len(window) == window_days:
            state = (max(window) - min(window)) > max_range_ms
            if state and prev_state is not True:
                alerts.append(_make_alert(rec.day, rule, detail))
            prev_state = state
        else:
            prev_state = None

        prev_day = rec.day

    return alerts


RULE_EVALUATORS = {
    "sla_breach": evaluate_sla_breach,
    "pct_spike": evaluate_pct_spike,
    "error_budget_burn": evaluate_error_budget_burn,
    "p95_volatility": evaluate_p95_volatility,
}


def evaluate_files(telemetry_path: str, rules_path: str) -> list[str]:
    """Load and validate inputs, run all rules, and return sorted alert lines."""
    telemetry_by_endpoint = load_telemetry(telemetry_path)
    rules = load_rules(rules_path)

    all_alerts: list[FiredAlert] = []
    for rule in rules:
        records = telemetry_by_endpoint.get(rule["endpoint"], [])
        if not records:
            continue
        evaluator = RULE_EVALUATORS[rule["type"]]
        all_alerts.extend(evaluator(records, rule))

    all_alerts.sort(key=lambda alert: (alert.day, alert.rule_id))
    return [alert.line for alert in all_alerts]


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print("Usage: python alerts.py <telemetry.csv> <rules.json>", file=sys.stderr)
        return 1

    try:
        alert_lines = evaluate_files(args[0], args[1])
    except (InputValidationError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    for line in alert_lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
