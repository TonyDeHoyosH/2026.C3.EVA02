#!/usr/bin/env python3
"""Run one measured cell and append one row using the playbook's fixed CSV schema."""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import queue
import signal
import statistics
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

from dotenv import load_dotenv
from pymongo import MongoClient

from docker_helpers import ROOT, container_id, inspect_container, service_name
from queries import MONGO_Q1, MONGO_Q2, POSTGRES_Q1, POSTGRES_Q2
from results_io import PROFILE_SLUGS, append_row

load_dotenv(ROOT / ".env")
RESULTS = ROOT / "results"
CSV_PATH = RESULTS / "benchmark_results.csv"
EXTRA_PATH = RESULTS / "extra_metrics.csv"
PORTS = {
    profile: {
        "mongodb": int(os.getenv(f"MONGO_{profile.upper()}_PORT", mongo_default)),
        "postgresql": int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", postgres_default)),
    }
    for profile, mongo_default, postgres_default in (
        ("a", 27018, 5434), ("b", 27019, 5435), ("c", 27020, 5436)
    )
}
EXTRA_FIELDS = (
    "timestamp_epoch", "engine", "profile", "query_id", "concurrency", "run_number",
    "documents_per_query", "queries_completed", "documents_processed", "cpu_usage_seconds",
    "cpu_seconds_per_1000_documents", "rss_mb_per_1000_corpus_documents", "telemetry_status",
)


def percentile(samples: list[float], fraction: float) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    index = max(0, min(len(ordered) - 1, math.ceil(fraction * len(ordered)) - 1))
    return ordered[index]


def fmt(value: float | int | None, digits: int = 3) -> str:
    return "" if value is None else f"{value:.{digits}f}"


def worker(engine: str, profile: str, query_id: str, duration: int, start_event, output_queue, comment: str) -> None:
    """Own one database connection in a dedicated process to avoid GIL effects."""
    latencies: list[float] = []
    errors: list[str] = []
    client = None
    conn = None
    cancelled_after_window = False
    try:
        profile_port = PORTS[profile][engine]
        if engine == "mongodb":
            client = MongoClient(
                f"mongodb://127.0.0.1:{profile_port}/",
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
                socketTimeoutMS=450000,
            )
            client.admin.command("ping")
            coll = client[os.getenv("MONGO_DB", "benchmark")]["orders"]
        else:
            import psycopg

            conn = psycopg.connect(
                host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
                port=int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", profile_port)),
                dbname=os.getenv("POSTGRES_DB", "benchmark"),
                user=os.getenv("POSTGRES_USER", "benchmark"),
                password=os.environ["POSTGRES_PASSWORD"],
                connect_timeout=5,
                autocommit=True,
            )
            conn.execute("SET statement_timeout TO 450000")
            if query_id == "Q2_WM4MB":
                conn.execute("SET work_mem TO '4MB'")
            elif query_id == "Q2_WM64MB":
                conn.execute("SET work_mem TO '64MB'")
        output_queue.put({"ready": True})
        start_event.wait()
        stop_at = time.monotonic() + duration
        while time.monotonic() < stop_at:
            started = time.perf_counter()
            if engine == "mongodb":
                if query_id == "Q1":
                    pipeline = MONGO_Q1
                    allow_disk = True
                else:
                    pipeline = MONGO_Q2
                    allow_disk = query_id == "Q2_DISK_ON"
                list(coll.aggregate(
                    pipeline,
                    allowDiskUse=allow_disk,
                    comment=comment,
                    maxTimeMS=450000,
                ))
            else:
                sql = POSTGRES_Q1 if query_id == "Q1" else POSTGRES_Q2
                conn.execute(sql).fetchall()
            elapsed = (time.perf_counter() - started) * 1000
            if time.monotonic() <= stop_at:
                latencies.append(elapsed)
    except KeyboardInterrupt:
        cancelled_after_window = True
    except Exception as exc:
        if "stop_at" in locals() and time.monotonic() >= stop_at:
            cancelled_after_window = True
        else:
            errors.append(f"{type(exc).__name__}: {exc}"[:500])
    finally:
        if client is not None:
            client.close()
        if conn is not None:
            conn.close()
        output_queue.put({"latencies_ms": latencies, "errors": errors, "cancelled_after_window": cancelled_after_window})


def run_concurrent(engine: str, profile: str, query_id: str, concurrency: int, duration: int, comment: str):
    context = mp.get_context("spawn")
    event = context.Event()
    out = context.Queue()
    processes = [
        context.Process(target=worker, args=(engine, profile, query_id, duration, event, out, f"{comment}-{worker_id}"))
        for worker_id in range(concurrency)
    ]
    for process in processes:
        process.start()
    ready = 0
    messages = []
    ready_deadline = time.monotonic() + 90
    while ready < concurrency and time.monotonic() < ready_deadline:
        try:
            message = out.get(timeout=0.5)
            if message.get("ready"):
                ready += 1
            else:
                messages.append(message)
        except queue.Empty:
            if not any(process.is_alive() for process in processes):
                break
    started_epoch = time.time()
    stop_at = time.monotonic() + duration
    event.set()
    while len(messages) < concurrency and time.monotonic() < stop_at:
        try:
            messages.append(out.get(timeout=min(0.25, max(0.01, stop_at - time.monotonic()))))
        except queue.Empty:
            if not any(process.is_alive() for process in processes):
                break
    # Cancel in-flight operations at the measurement boundary so a slow query
    # cannot extend a cell by several minutes, especially at 50-way contention.
    for process in processes:
        if process.is_alive() and process.pid:
            try:
                os.kill(process.pid, signal.SIGINT)
            except ProcessLookupError:
                pass
    cleanup_deadline = time.monotonic() + 10
    while len(messages) < concurrency and time.monotonic() < cleanup_deadline:
        try:
            messages.append(out.get(timeout=0.25))
        except queue.Empty:
            if not any(process.is_alive() for process in processes):
                break
    for process in processes:
        process.join(timeout=0)
    remaining = [process for process in processes if process.is_alive()]
    for process in remaining:
        process.terminate()
    for process in remaining:
        process.join(timeout=2)
        messages.append({"latencies_ms": [], "errors": ["worker did not stop after measurement boundary"], "cancelled_after_window": False})
    while True:
        try:
            message = out.get_nowait()
            if not message.get("ready"):
                messages.append(message)
        except queue.Empty:
            break
    out.close()
    latencies = [value for message in messages for value in message["latencies_ms"]]
    errors = [value for message in messages for value in message["errors"]]
    if len(messages) < concurrency:
        errors.append(f"received results from {len(messages)} of {concurrency} workers")
    cancelled = sum(1 for message in messages if message.get("cancelled_after_window"))
    return latencies, errors, started_epoch, time.time(), cancelled


def query_range(prometheus_url: str, expression: str, start: float, end: float):
    params = urlencode({"query": expression, "start": start, "end": end, "step": 1})
    with urlopen(f"{prometheus_url.rstrip('/')}/api/v1/query_range?{params}", timeout=10) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("status") != "success":
        raise RuntimeError("Prometheus returned a non-success response")
    series = payload.get("data", {}).get("result", [])
    return [float(value[1]) for item in series for value in item.get("values", []) if value[1] not in ("NaN", "+Inf", "-Inf")]


def telemetry(service: str, started: float, finished: float) -> dict:
    url = os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9091")
    label = f'container_label_com_docker_compose_service="{service}"'
    result = {"cpu_throttled_seconds": None, "max_rss_mb": None, "cpu_usage_seconds": None}
    try:
        throttled = query_range(url, f"sum(container_cpu_cfs_throttled_seconds_total{{{label}}})", started, finished)
        if len(throttled) >= 2:
            result["cpu_throttled_seconds"] = max(0.0, throttled[-1] - throttled[0])
        rss = query_range(url, f"max(container_memory_rss{{{label}}})", started, finished)
        if rss:
            result["max_rss_mb"] = max(rss) / (1024 * 1024)
        cpu = query_range(url, f"sum(container_cpu_usage_seconds_total{{{label}}})", started, finished)
        if len(cpu) >= 2:
            result["cpu_usage_seconds"] = max(0.0, cpu[-1] - cpu[0])
    except Exception as exc:
        result["error"] = f"Prometheus: {type(exc).__name__}: {exc}"
    return result


def recursive_used_disk(value) -> list[bool]:
    found = []
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "usedDisk" and isinstance(child, bool):
                found.append(child)
            found.extend(recursive_used_disk(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(recursive_used_disk(child))
    return found


def mongo_spill_explain(query_id: str, profile: str):
    client = MongoClient(f"mongodb://127.0.0.1:{PORTS[profile]['mongodb']}/", serverSelectionTimeoutMS=5000)
    try:
        db = client[os.getenv("MONGO_DB", "benchmark")]
        pipeline = MONGO_Q1 if query_id == "Q1" else MONGO_Q2
        allow_disk = query_id != "Q2_DISK_OFF"
        command = {
            "aggregate": "orders", "pipeline": pipeline, "cursor": {},
            "allowDiskUse": allow_disk, "comment": "eva02-post-run-spill-check",
        }
        explain = db.command({"explain": command, "verbosity": "executionStats"})
        values = recursive_used_disk(explain)
        return any(values) if values else None
    finally:
        client.close()


def postgres_spill(service: str, started: float):
    try:
        since = datetime.fromtimestamp(started, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        result = subprocess.run(
            ["docker", "compose", "logs", "--no-color", "--since", since, service],
            cwd=ROOT, text=True, capture_output=True, check=True, timeout=30,
        )
        lines = result.stdout.splitlines()
        return any("temporary file:" in line.lower() for line in lines)
    except Exception:
        return None


def container_oom(service: str) -> bool | None:
    try:
        state = inspect_container(container_id(service)).get("State", {})
        return bool(state.get("OOMKilled", False))
    except Exception:
        return None


def append_extra(path: Path, row: dict, cpu_usage: float | None, documents_per_query: int, queries_completed: int,
                 rss: float | None, telemetry_ok: bool) -> None:
    processed = documents_per_query * queries_completed
    cpu_per_1000 = (cpu_usage / (processed / 1000)) if cpu_usage is not None and processed else None
    rss_per_1000 = (rss / (documents_per_query / 1000)) if rss is not None and documents_per_query else None
    values = {
        "timestamp_epoch": row["timestamp_epoch"], "engine": row["engine"], "profile": row["profile"],
        "query_id": row["query_id"], "concurrency": row["concurrency"], "run_number": row["run_number"],
        "documents_per_query": documents_per_query, "queries_completed": queries_completed,
        "documents_processed": processed, "cpu_usage_seconds": fmt(cpu_usage),
        "cpu_seconds_per_1000_documents": fmt(cpu_per_1000),
        "rss_mb_per_1000_corpus_documents": fmt(rss_per_1000),
        "telemetry_status": "observed" if telemetry_ok else "incomplete",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    exists = path.exists() and path.stat().st_size > 0
    import csv

    with path.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=EXTRA_FIELDS, lineterminator="\n")
        if not exists:
            writer.writeheader()
        writer.writerow(values)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("mongodb", "postgresql"), required=True)
    parser.add_argument("--profile", choices=("a", "b", "c"), required=True)
    parser.add_argument("--query", required=True)
    parser.add_argument("--concurrency", type=int, choices=(1, 10, 50), required=True)
    parser.add_argument("--run-number", type=int, choices=(1, 2, 3), required=True)
    parser.add_argument("--warmup", type=int, default=int(os.getenv("WARMUP_SECONDS", "60")))
    parser.add_argument("--duration", type=int, default=int(os.getenv("MEASURE_SECONDS", "300")))
    parser.add_argument("--csv", type=Path, default=CSV_PATH)
    parser.add_argument("--extra-csv", type=Path, default=EXTRA_PATH)
    parser.add_argument("--documents-per-query", type=int, required=True)
    args = parser.parse_args()
    if args.engine == "mongodb" and args.query not in ("Q1", "Q2_DISK_OFF", "Q2_DISK_ON"):
        parser.error("query_id does not belong to MongoDB")
    if args.engine == "postgresql" and args.query not in ("Q1", "Q2_WM4MB", "Q2_WM64MB"):
        parser.error("query_id does not belong to PostgreSQL")

    service = service_name(args.engine, args.profile)
    marker = f"eva02-{uuid.uuid4().hex}"
    warmup_errors = []
    warmup_cancelled = 0
    if args.warmup:
        warmup_latencies, warmup_errors, _, _, warmup_cancelled = run_concurrent(
            args.engine, args.profile, args.query, args.concurrency, args.warmup, marker + "-warmup"
        )
        print(f"Warmup: {len(warmup_latencies)} operations; errors={len(warmup_errors)}; "
              f"cancelled at window end={warmup_cancelled}", flush=True)
    latencies, errors, start_epoch, finished_epoch, cancelled = run_concurrent(
        args.engine, args.profile, args.query, args.concurrency, args.duration, marker
    )
    elapsed = args.duration
    metrics = telemetry(service, start_epoch, min(finished_epoch, start_epoch + elapsed))
    oom = container_oom(service)
    if args.engine == "mongodb":
        try:
            spill = mongo_spill_explain(args.query, args.profile)
        except Exception as exc:
            spill = None
            errors.append(f"Mongo explain spill check: {type(exc).__name__}: {exc}")
    else:
        spill = postgres_spill(service, start_epoch)

    qps = len(latencies) / elapsed if elapsed else 0
    row = {
        "timestamp_epoch": int(start_epoch),
        "engine": args.engine,
        "profile": PROFILE_SLUGS[args.profile],
        "query_id": args.query,
        "concurrency": args.concurrency,
        "run_number": args.run_number,
        "throughput_qps": fmt(qps),
        "latency_p50_ms": fmt(percentile(latencies, 0.50)),
        "latency_p95_ms": fmt(percentile(latencies, 0.95)),
        "latency_p99_ms": fmt(percentile(latencies, 0.99)),
        "cpu_throttled_seconds": fmt(metrics["cpu_throttled_seconds"]),
        "max_rss_mb": fmt(metrics["max_rss_mb"]),
        "disk_spill": "" if spill is None else str(spill).lower(),
        "status": "error",
    }
    if oom:
        row["status"] = "oom"
    elif errors or not latencies or metrics["cpu_throttled_seconds"] is None or metrics["max_rss_mb"] is None or spill is None:
        row["status"] = "error"
    elif spill:
        row["status"] = "spill"
    else:
        row["status"] = "ok"
    append_row(args.csv, row)

    manifest_path = Path(os.getenv("DATASET_PATH", "data/orders.ndjson"))
    manifest_path = manifest_path if manifest_path.is_absolute() else ROOT / manifest_path
    manifest_file = manifest_path.with_suffix(manifest_path.suffix + ".manifest.json")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8")) if manifest_file.exists() else {}
    docs_per_query = args.documents_per_query
    append_extra(
        args.extra_csv, row, metrics["cpu_usage_seconds"], docs_per_query, len(latencies),
        metrics["max_rss_mb"], metrics["cpu_usage_seconds"] is not None and metrics["max_rss_mb"] is not None,
    )
    print(json.dumps({
        "row": row,
        "warmup_errors": warmup_errors if args.warmup else [],
        "measurement_errors": errors[:5],
        "queries_completed": len(latencies),
        "dataset_q2_matches": manifest.get("q2_matching_orders"),
        "telemetry_error": metrics.get("error"),
        "measurement_duration_seconds": elapsed,
        "workers_cancelled_at_window_end": cancelled,
        "warmup_workers_cancelled_at_window_end": warmup_cancelled,
    }, indent=2))
    return 0 if row["status"] in ("ok", "spill") else 2


if __name__ == "__main__":
    raise SystemExit(main())
