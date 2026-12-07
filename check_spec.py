#!/usr/bin/env python3
"""Validate the fixed playbook CSV schema, values, and matrix coverage."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

from results_io import CSV_FIELDS, EXPECTED_KEYS, QUERY_IDS, read_rows, key_for


def validate(path: Path, partial: bool = False) -> list[str]:
    errors: list[str] = []
    try:
        rows = read_rows(path)
    except (OSError, ValueError, UnicodeError) as exc:
        return [str(exc)]
    if not path.exists():
        return [f"CSV file does not exist: {path}"]
    keys = []
    for row_no, row in enumerate(rows, start=2):
        if tuple(row.keys()) != CSV_FIELDS:
            errors.append(f"line {row_no}: column count/order differs from the playbook")
            continue
        key = key_for(row)
        keys.append(key)
        engine, profile, query_id, concurrency, run_number = key
        if engine not in ("mongodb", "postgresql"):
            errors.append(f"line {row_no}: invalid engine {engine}")
        if profile not in ("PROFILE_A_BASELINE", "PROFILE_B_MEDIUM", "PROFILE_C_SEVERE"):
            errors.append(f"line {row_no}: invalid profile {profile}")
        if query_id not in QUERY_IDS.get(engine, ()):
            errors.append(f"line {row_no}: invalid query_id {query_id} for {engine}")
        if concurrency not in ("1", "10", "50"):
            errors.append(f"line {row_no}: invalid concurrency {concurrency}")
        if run_number not in ("1", "2", "3"):
            errors.append(f"line {row_no}: invalid run_number {run_number}")
        if row["status"] not in ("ok", "spill", "oom", "error"):
            errors.append(f"line {row_no}: invalid status {row['status']}")
        for field in CSV_FIELDS[6:12]:
            value = row[field]
            if value == "":
                continue
            try:
                parsed = float(value)
                if not math.isfinite(parsed) or parsed < 0:
                    raise ValueError
            except ValueError:
                errors.append(f"line {row_no}: {field} must be a nonnegative finite number or blank")
        if row["disk_spill"] not in ("", "true", "false"):
            errors.append(f"line {row_no}: disk_spill must be true, false, or blank")
        p50, p95, p99 = (row[name] for name in ("latency_p50_ms", "latency_p95_ms", "latency_p99_ms"))
        try:
            if all(value != "" for value in (p50, p95, p99)) and not (float(p50) <= float(p95) <= float(p99)):
                errors.append(f"line {row_no}: percentiles must satisfy P50 <= P95 <= P99")
        except ValueError:
            pass
        try:
            if int(row["timestamp_epoch"]) <= 0:
                raise ValueError
        except ValueError:
            errors.append(f"line {row_no}: timestamp_epoch must be a positive integer")
    if len(keys) != len(set(keys)):
        errors.append("CSV contains duplicate matrix/repetition keys")
    unsupported = set(keys) - EXPECTED_KEYS
    if unsupported:
        errors.append(f"CSV contains {len(unsupported)} unsupported keys")
    if not partial:
        missing = EXPECTED_KEYS - set(keys)
        if missing:
            errors.append(f"CSV is incomplete: {len(missing)} of {len(EXPECTED_KEYS)} expected rows are missing")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--partial", action="store_true", help="validate rows without requiring full matrix coverage")
    args = parser.parse_args()
    errors = validate(args.csv, partial=args.partial)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    rows = len(read_rows(args.csv))
    expected = len(EXPECTED_KEYS)
    print(f"Valid CSV: {rows} rows; {expected} expected matrix/repetition keys" + (" (partial allowed)" if args.partial else " (complete)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
