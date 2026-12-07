"""Fixed CSV schema and append-only matrix helpers."""

from __future__ import annotations

import csv
from pathlib import Path

CSV_FIELDS = (
    "timestamp_epoch", "engine", "profile", "query_id", "concurrency", "run_number",
    "throughput_qps", "latency_p50_ms", "latency_p95_ms", "latency_p99_ms",
    "cpu_throttled_seconds", "max_rss_mb", "disk_spill", "status",
)
ENGINES = ("mongodb", "postgresql")
PROFILES = ("PROFILE_A_BASELINE", "PROFILE_B_MEDIUM", "PROFILE_C_SEVERE")
PROFILE_SLUGS = {"a": PROFILES[0], "b": PROFILES[1], "c": PROFILES[2]}
CONCURRENCIES = (1, 10, 50)
STATUSES = ("ok", "spill", "oom", "error")
QUERY_IDS = {
    "mongodb": ("Q1", "Q2_DISK_OFF", "Q2_DISK_ON"),
    "postgresql": ("Q1", "Q2_WM4MB", "Q2_WM64MB"),
}
EXPECTED_KEYS = {
    (engine, profile, query_id, str(concurrency), str(run_number))
    for engine in ENGINES
    for profile in PROFILES
    for query_id in QUERY_IDS[engine]
    for concurrency in CONCURRENCIES
    for run_number in (1, 2, 3)
}


def key_for(row: dict) -> tuple[str, str, str, str, str]:
    return (row["engine"], row["profile"], row["query_id"], str(row["concurrency"]), str(row["run_number"]))


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != CSV_FIELDS:
            raise ValueError(f"CSV header does not match the fixed 14-column schema: {path}")
        return list(reader)


def append_row(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists() and path.stat().st_size > 0
    with path.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS, lineterminator="\n")
        if not exists:
            writer.writeheader()
        writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})


def blank_row(engine: str, profile: str, query_id: str, concurrency: int, run_number: int, status: str) -> dict:
    import time

    return {
        "timestamp_epoch": int(time.time()),
        "engine": engine,
        "profile": PROFILE_SLUGS[profile],
        "query_id": query_id,
        "concurrency": concurrency,
        "run_number": run_number,
        "throughput_qps": "",
        "latency_p50_ms": "",
        "latency_p95_ms": "",
        "latency_p99_ms": "",
        "cpu_throttled_seconds": "",
        "max_rss_mb": "",
        "disk_spill": "",
        "status": status,
    }
