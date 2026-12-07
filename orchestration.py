#!/usr/bin/env python3
"""Prepare databases and run/resume the complete 162-row measurement matrix."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from urllib.error import URLError
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen

from dotenv import load_dotenv

from docker_helpers import ROOT, compose, container_id, inspect_container, service_name
from results_io import EXPECTED_KEYS, PROFILE_SLUGS, QUERY_IDS, append_row, blank_row, key_for, read_rows

load_dotenv(ROOT / ".env")
DATA_PATH = ROOT / os.getenv("DATASET_PATH", "data/orders.ndjson")
DATA_COUNT = int(os.getenv("DATASET_COUNT", "500000"))
DATA_SEED = int(os.getenv("RANDOM_SEED", "20261205"))
CSV_DEFAULT = ROOT / "results" / "benchmark_results.csv"
PROFILES = ("a", "b", "c")
ENGINES = ("mongodb", "postgresql")
CONCURRENCIES = (1, 10, 50)
RUNS = (1, 2, 3)
PROFILE_LIMITS = {
    "a": {"name": "PROFILE_A_BASELINE", "cpus": 4.0, "memory_mb": 4096},
    "b": {"name": "PROFILE_B_MEDIUM", "cpus": 2.0, "memory_mb": 2048},
    "c": {"name": "PROFILE_C_SEVERE", "cpus": 1.0, "memory_mb": 1024},
}


def log(message: str, stream) -> None:
    line = f"{datetime.now(timezone.utc).isoformat()} {message}"
    print(line, flush=True)
    stream.write(line + "\n")
    stream.flush()


def checked(command: list[str], stream, timeout: int = 120, allow_error: bool = False):
    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=timeout)
    if result.stdout:
        stream.write(result.stdout)
    if result.stderr:
        stream.write(result.stderr)
    stream.flush()
    if result.returncode and not allow_error:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(command)}\n{result.stderr[-1000:]}")
    return result


def service_profile(profile: str) -> str:
    return f"profile-{profile}"


def stop_all_databases(stream) -> None:
    for profile in PROFILES:
        for engine in ENGINES:
            service = service_name(engine, profile)
            checked(["docker", "compose", "--profile", service_profile(profile), "stop", service], stream, allow_error=True)


def prometheus_ready() -> None:
    url = os.getenv("PROMETHEUS_URL", "http://127.0.0.1:9091")
    deadline = time.monotonic() + 45
    last_error = "not ready"
    while time.monotonic() < deadline:
        try:
            with urlopen(f"{url.rstrip('/')}/-/ready", timeout=5) as response:
                if response.status != 200:
                    raise RuntimeError("Prometheus readiness endpoint did not return HTTP 200")
            ready = True
            for job in ("cadvisor", "node-exporter"):
                params_url = f"{url.rstrip('/')}/api/v1/query?query=up%7Bjob%3D%22{job}%22%7D"
                with urlopen(params_url, timeout=5) as response:
                    data = json.loads(response.read().decode("utf-8"))
                samples = data.get("data", {}).get("result", [])
                if not samples or any(sample.get("value", [None, "0"])[1] != "1" for sample in samples):
                    ready = False
                    last_error = f"Prometheus target is not UP: {job}"
                    break
            if ready:
                return
        except (URLError, TimeoutError, RuntimeError, ValueError) as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        time.sleep(2)
    raise RuntimeError(f"Prometheus targets did not become ready in time: {last_error}")


def start_service(profile: str, engine: str, stream) -> str:
    stop_all_databases(stream)
    service = service_name(engine, profile)
    profile_arg = service_profile(profile)
    checked(
        ["docker", "compose", "--profile", profile_arg, "up", "-d", "--wait",
         "prometheus", "cadvisor", "node-exporter", service],
        stream,
        timeout=240,
    )
    prometheus_ready()
    cid = container_id(service)
    return cid


def ensure_dataset() -> dict:
    from synthetic_data_generator import generate

    manifest_path = DATA_PATH.with_suffix(DATA_PATH.suffix + ".manifest.json")
    if not DATA_PATH.exists():
        return generate(DATA_PATH, DATA_COUNT, DATA_SEED)
    if not manifest_path.exists():
        raise RuntimeError(f"Dataset exists without its manifest: {manifest_path}; move it aside or regenerate deliberately")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("records") != DATA_COUNT or manifest.get("seed") != DATA_SEED:
        raise RuntimeError("Existing dataset manifest does not match DATASET_COUNT/RANDOM_SEED in .env")
    return manifest


def static_metadata(dataset: dict) -> dict:
    memory = {}
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith(("MemTotal:", "MemAvailable:")):
                key, value, *_ = line.split()
                memory[key.rstrip(":")] = int(value) * 1024
    return {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "os": platform.platform(),
        "kernel": platform.release(),
        "architecture": platform.machine(),
        "logical_cpus_visible_to_wsl": os.cpu_count(),
        "memory_bytes_visible_to_wsl": memory,
        "cgroups_v2": Path("/sys/fs/cgroup/cgroup.controllers").exists(),
        "python": sys.version,
        "docker_version": checked(["docker", "version", "--format", "{{json .Server}}"], _NullStream()).stdout.strip(),
        "docker_compose_version": checked(["docker", "compose", "version", "--short"], _NullStream()).stdout.strip(),
        "dataset": dataset,
        "matrix": {"cells": 54, "repetitions": 3, "rows": 162, "query_variants": QUERY_IDS},
        "measurement_protocol_seconds": {
            "warmup": int(os.getenv("WARMUP_SECONDS", "60")),
            "measurement": int(os.getenv("MEASURE_SECONDS", "300")),
            "cooldown": int(os.getenv("COOLDOWN_SECONDS", "60")),
        },
        "profile_resource_targets": PROFILE_LIMITS,
        "engines": {"mongodb": "mongo:9.0.8", "postgresql": "postgres:18.7"},
        "telemetry_images": {
            "prometheus": "prom/prometheus:v3.15.1",
            "cadvisor": "ghcr.io/google/cadvisor:v0.61.1",
            "node_exporter": "prom/node-exporter:v1.13.1",
        },
    }


class _NullStream:
    def write(self, value):
        return len(value)

    def flush(self):
        return None


def record_container_metadata(metadata: dict, profile: str, engine: str, cid: str) -> None:
    container = inspect_container(cid)
    host = container.get("HostConfig", {})
    metadata.setdefault("effective_containers", {})[f"{engine}-{profile}"] = {
        "id": cid,
        "image": container.get("Config", {}).get("Image"),
        "repo_digests": container.get("Image"),
        "memory_limit_bytes": host.get("Memory"),
        "memory_swap_limit_bytes": host.get("MemorySwap"),
        "memory_swappiness": host.get("MemorySwappiness"),
        "nano_cpus": host.get("NanoCpus"),
        "oom_kill_disable": host.get("OomKillDisable"),
    }
    image_id = container.get("Image")
    if image_id:
        image_result = subprocess.run(["docker", "image", "inspect", image_id], text=True, capture_output=True)
        if image_result.returncode == 0:
            metadata["effective_containers"][f"{engine}-{profile}"]["repo_digests"] = json.loads(image_result.stdout)[0].get("RepoDigests", [])
    settings = {}
    try:
        if engine == "mongodb":
            from pymongo import MongoClient

            port = int(os.getenv(f"MONGO_{profile.upper()}_PORT", {"a": 27018, "b": 27019, "c": 27020}[profile]))
            client = MongoClient(f"mongodb://127.0.0.1:{port}/", serverSelectionTimeoutMS=3000)
            try:
                status = client.admin.command("serverStatus")
                settings = {
                    "version": status.get("version"),
                    "wiredtiger_cache_max_bytes": status.get("wiredTiger", {}).get("cache", {}).get("maximum bytes configured"),
                }
            finally:
                client.close()
        else:
            import psycopg

            port = int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", {"a": 5434, "b": 5435, "c": 5436}[profile]))
            with psycopg.connect(
                host=os.getenv("POSTGRES_HOST", "127.0.0.1"), port=port,
                dbname=os.getenv("POSTGRES_DB", "benchmark"), user=os.getenv("POSTGRES_USER", "benchmark"),
                password=os.environ["POSTGRES_PASSWORD"], connect_timeout=3,
            ) as conn:
                settings = {row[0]: {"setting": row[1], "unit": row[2]} for row in conn.execute(
                    "SELECT name, setting, unit FROM pg_settings "
                    "WHERE name IN ('work_mem', 'shared_buffers', 'effective_cache_size', 'temp_file_limit') "
                    "ORDER BY name"
                ).fetchall()}
                settings["version"] = conn.execute("SELECT current_setting('server_version')").fetchone()[0]
    except Exception as exc:
        settings = {"capture_error": f"{type(exc).__name__}: {exc}"}
    metadata["effective_containers"][f"{engine}-{profile}"]["engine_settings"] = settings


def prepare_all(dataset: dict, metadata: dict, stream, load: bool = True) -> None:
    for profile in PROFILES:
        for engine in ENGINES:
            cid = start_service(profile, engine, stream)
            record_container_metadata(metadata, profile, engine, cid)
            if load:
                command = [sys.executable, str(ROOT / "load_data.py"), "--engine", engine,
                           "--profile", profile, "--dataset", str(DATA_PATH), "--expected", str(DATA_COUNT)]
                checked(command, stream, timeout=7200)
                log(f"loaded {DATA_COUNT} records into {engine}-{profile}", stream)
            checked(["docker", "compose", "--profile", service_profile(profile), "stop", service_name(engine, profile)], stream)
    RESULTS = ROOT / "results"
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "run_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")


def flush_cache(stream) -> bool:
    result = subprocess.run(
        ["sudo", "-n", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"],
        cwd=ROOT, text=True, capture_output=True, timeout=30,
    )
    stream.write(result.stdout)
    stream.write(result.stderr)
    stream.flush()
    return result.returncode == 0


def matrix_keys():
    for profile in PROFILES:
        for engine in ENGINES:
            for query_id in QUERY_IDS[engine]:
                for concurrency in CONCURRENCIES:
                    for run_number in RUNS:
                        yield engine, PROFILE_SLUGS[profile], query_id, str(concurrency), str(run_number)


def documents_per_query(query_id: str, dataset: dict) -> int:
    return int(dataset["records"] if query_id == "Q1" else dataset["q2_matching_orders"])


def run_pilot(args, dataset: dict, stream) -> int:
    pilot_path = ROOT / "results" / "pilot.csv"
    if pilot_path.exists():
        raise RuntimeError(f"Pilot CSV already exists; refusing to overwrite: {pilot_path}")
    engine, profile, query_id, concurrency, run_number = "mongodb", "a", "Q1", 1, 1
    start_service(profile, engine, stream)
    try:
        if not flush_cache(stream):
            raise RuntimeError("WSL cache flush failed before pilot; no measurement was run")
        command = [sys.executable, str(ROOT / "benchmark_runner.py"), "--engine", engine,
               "--profile", profile, "--query", query_id, "--concurrency", str(concurrency),
               "--run-number", str(run_number), "--csv", str(pilot_path),
               "--extra-csv", str(ROOT / "results" / "pilot-extra.csv"),
               "--documents-per-query", str(documents_per_query(query_id, dataset))]
        result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=900)
        stream.write(result.stdout)
        stream.write(result.stderr)
        from check_spec import validate
        errors = validate(pilot_path, partial=True)
        if result.returncode not in (0, 2) or errors:
            raise RuntimeError(f"Pilot did not validate: {errors or result.stderr}")
        return 0 if result.returncode == 0 else 1
    finally:
        checked(["docker", "compose", "--profile", "profile-a", "stop", "mongodb-a"], stream, allow_error=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=CSV_DEFAULT)
    parser.add_argument("--dry-run", action="store_true", help="print matrix size and estimated runtime only")
    parser.add_argument("--prepare-only", action="store_true", help="generate data and load all six database profiles")
    parser.add_argument("--pilot", action="store_true", help="run one full-duration MongoDB A/Q1/concurrency-1 pilot")
    parser.add_argument("--resume", action="store_true", help="append only missing matrix keys; existing rows remain immutable")
    parser.add_argument("--skip-prepare", action="store_true", help="use the existing dataset and database volumes")
    parser.add_argument("--skip-plans", action="store_true", help="do not execute the requested A/C explain-plan capture after the matrix")
    args = parser.parse_args()
    csv_path = args.csv if args.csv.is_absolute() else ROOT / args.csv
    seconds = int(os.getenv("WARMUP_SECONDS", "60")) + int(os.getenv("MEASURE_SECONDS", "300")) + int(os.getenv("COOLDOWN_SECONDS", "60"))
    rows = 54 * 3
    if args.dry_run:
        print(json.dumps({"cells": 54, "repetitions": 3, "rows": rows, "estimated_measurement_hours": round(rows * seconds / 3600, 2), "matrix_queries": QUERY_IDS}, indent=2))
        return 0
    if args.pilot and (args.resume or args.prepare_only):
        parser.error("--pilot cannot be combined with --resume or --prepare-only")
    if not args.resume and not args.pilot and not args.prepare_only and csv_path.exists():
        parser.error(f"Refusing to overwrite existing CSV; use --resume or select another --csv: {csv_path}")
    if args.resume and not csv_path.exists():
        parser.error("--resume requires an existing CSV")

    RESULTS = ROOT / "results"
    (RESULTS / "logs").mkdir(parents=True, exist_ok=True)
    log_path = RESULTS / "logs" / "execution.log"
    with log_path.open("a", encoding="utf-8") as stream:
        log(f"start; command={sys.argv}", stream)
        dataset = ensure_dataset()
        metadata = static_metadata(dataset)
        if not args.skip_prepare:
            prepare_all(dataset, metadata, stream, load=True)
        if args.prepare_only:
            print("Preparation complete. All six profile/engine stores contain the corpus.")
            return 0
        if args.pilot:
            return run_pilot(args, dataset, stream)

        if args.resume:
            from check_spec import validate
            errors = validate(csv_path, partial=True)
            if errors:
                parser.error("Existing CSV is not safe to resume: " + "; ".join(errors))
            existing = {key_for(row) for row in read_rows(csv_path)}
        else:
            existing = set()
        log(f"matrix begins; {len(existing)} rows already recorded", stream)
        warmup = int(os.getenv("WARMUP_SECONDS", "60"))
        measure = int(os.getenv("MEASURE_SECONDS", "300"))
        cooldown = int(os.getenv("COOLDOWN_SECONDS", "60"))
        active = None
        for engine, full_profile, query_id, concurrency, run_number in matrix_keys():
            key = (engine, full_profile, query_id, concurrency, run_number)
            if key in existing:
                continue
            profile = {value["name"]: name for name, value in PROFILE_LIMITS.items()}[full_profile]
            if active != (profile, engine):
                cid = start_service(profile, engine, stream)
                record_container_metadata(metadata, profile, engine, cid)
                active = (profile, engine)
                (RESULTS / "run_metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
            log(f"cell {key}", stream)
            if not flush_cache(stream):
                row = blank_row(engine, full_profile, query_id, int(concurrency), int(run_number), "error")
                append_row(csv_path, row)
                log(f"cache flush failed for {key}; recorded error and skipped measurement", stream)
            else:
                command = [sys.executable, str(ROOT / "benchmark_runner.py"), "--engine", engine,
                           "--profile", profile, "--query", query_id, "--concurrency", concurrency,
                           "--run-number", run_number, "--warmup", str(warmup), "--duration", str(measure),
                           "--csv", str(csv_path), "--documents-per-query",
                           str(documents_per_query(query_id, dataset))]
                before = len(read_rows(csv_path)) if csv_path.exists() else 0
                timed_out = False
                try:
                    result = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=warmup + measure + 420)
                    stream.write(result.stdout)
                    stream.write(result.stderr)
                    stream.flush()
                except subprocess.TimeoutExpired as exc:
                    timed_out = True
                    stream.write((exc.stdout or "") if isinstance(exc.stdout, str) else "")
                    stream.write((exc.stderr or "") if isinstance(exc.stderr, str) else "")
                    stream.flush()
                after_rows = read_rows(csv_path)
                if len(after_rows) == before:
                    row = blank_row(engine, full_profile, query_id, int(concurrency), int(run_number), "error")
                    append_row(csv_path, row)
                    reason = "cell runner timeout" if timed_out else f"runner failed before row write (exit={result.returncode})"
                    log(f"{reason}; recorded error row", stream)
                else:
                    if timed_out:
                        log(f"cell runner timed out after writing row; row status={after_rows[-1]['status']}", stream)
                    else:
                        log(f"runner finished exit={result.returncode}; row status={after_rows[-1]['status']}", stream)
                if timed_out:
                    checked(["docker", "compose", "--profile", service_profile(profile), "stop", service_name(engine, profile)], stream, allow_error=True)
                    active = None
            existing.add(key)
            time.sleep(cooldown)
            if not any(
                item[1] == full_profile and item[0] == engine and item not in existing
                for item in matrix_keys()
            ):
                checked(["docker", "compose", "--profile", service_profile(profile), "stop", service_name(engine, profile)], stream)
                active = None

        stop_all_databases(stream)
        from check_spec import validate
        errors = validate(csv_path, partial=False)
        if errors:
            log("matrix ended with validation errors: " + "; ".join(errors), stream)
            return 1
        if not args.skip_plans:
            plans = subprocess.run([sys.executable, str(ROOT / "capture_plans.py"), "--profiles", "a", "c"], cwd=ROOT, text=True, capture_output=True, timeout=4 * 60 * 60)
            stream.write(plans.stdout)
            stream.write(plans.stderr)
            if plans.returncode:
                log("plan capture had failures; report will mark missing plans", stream)
        report = subprocess.run([sys.executable, str(ROOT / "analyze_results.py"), "--csv", str(csv_path)], cwd=ROOT, text=True, capture_output=True, timeout=600)
        stream.write(report.stdout)
        stream.write(report.stderr)
        if report.returncode:
            log("report generation failed", stream)
            return 1
        log("matrix complete and report generated", stream)
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("Interrupted. Existing CSV rows are preserved; resume with --resume.", file=sys.stderr)
        raise SystemExit(130)
    except Exception as exc:
        print(f"orchestration: {type(exc).__name__}: {exc}", file=sys.stderr)
        for profile in PROFILES:
            for engine in ENGINES:
                compose("--profile", service_profile(profile), "stop", service_name(engine, profile), check=False)
        raise SystemExit(1)
