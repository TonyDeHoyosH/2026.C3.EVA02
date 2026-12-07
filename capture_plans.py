#!/usr/bin/env python3
"""Save MongoDB executionStats and PostgreSQL EXPLAIN ANALYZE plans for profiles A/C."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pymongo import MongoClient

from docker_helpers import ROOT, compose, service_name
from queries import MONGO_Q1, MONGO_Q2, POSTGRES_Q1, POSTGRES_Q2

load_dotenv(ROOT / ".env")
PORTS = {
    profile: {
        "mongodb": int(os.getenv(f"MONGO_{profile.upper()}_PORT", mongo_default)),
        "postgresql": int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", postgres_default)),
    }
    for profile, mongo_default, postgres_default in (
        ("a", 27018, 5434), ("b", 27019, 5435), ("c", 27020, 5436)
    )
}


def stop_databases() -> None:
    for profile in ("a", "b", "c"):
        for engine in ("mongodb", "postgresql"):
            compose("--profile", f"profile-{profile}", "stop", service_name(engine, profile), check=False)


def start_database(profile: str, engine: str) -> None:
    stop_databases()
    compose("--profile", f"profile-{profile}", "up", "-d", "--wait", service_name(engine, profile), timeout=240)


def capture_mongo(profile: str, query_id: str, path: Path) -> None:
    client = MongoClient(f"mongodb://127.0.0.1:{PORTS[profile]['mongodb']}/", serverSelectionTimeoutMS=5000)
    try:
        db = client[os.getenv("MONGO_DB", "benchmark")]
        query = MONGO_Q1 if query_id == "Q1" else MONGO_Q2
        allow_disk = query_id != "Q2_DISK_OFF"
        command = {
            "aggregate": "orders", "pipeline": query, "cursor": {},
            "allowDiskUse": allow_disk, "comment": f"eva02-plan-{profile}-{query_id}",
        }
        payload = db.command({"explain": command, "verbosity": "executionStats"})
        path.write_text(json.dumps(payload, indent=2, default=str) + "\n", encoding="utf-8")
    finally:
        client.close()


def capture_postgres(profile: str, query_id: str, path: Path) -> None:
    conn = psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", PORTS[profile]["postgresql"])),
        dbname=os.getenv("POSTGRES_DB", "benchmark"),
        user=os.getenv("POSTGRES_USER", "benchmark"),
        password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=5,
    )
    try:
        with conn.cursor() as cur:
            if query_id == "Q2_WM4MB":
                cur.execute("SET work_mem TO '4MB'")
                query = POSTGRES_Q2
            elif query_id == "Q2_WM64MB":
                cur.execute("SET work_mem TO '64MB'")
                query = POSTGRES_Q2
            else:
                query = POSTGRES_Q1
            cur.execute("EXPLAIN (ANALYZE, BUFFERS, VERBOSE, FORMAT JSON) " + query)
            plan = cur.fetchone()[0]
        path.write_text(json.dumps(plan, indent=2, default=str) + "\n", encoding="utf-8")
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", nargs="+", choices=("a", "b", "c"), default=("a", "c"))
    args = parser.parse_args()
    out_dir = ROOT / "results" / "plans"
    out_dir.mkdir(parents=True, exist_ok=True)
    errors = []
    for profile in args.profiles:
        for engine in ("mongodb", "postgresql"):
            start_database(profile, engine)
            queries = ("Q1", "Q2_DISK_OFF", "Q2_DISK_ON") if engine == "mongodb" else ("Q1", "Q2_WM4MB", "Q2_WM64MB")
            for query_id in queries:
                path = out_dir / f"{engine}-{profile.upper()}-{query_id}.json"
                try:
                    if engine == "mongodb":
                        capture_mongo(profile, query_id, path)
                    else:
                        capture_postgres(profile, query_id, path)
                    print(f"captured {path.relative_to(ROOT)}")
                except Exception as exc:
                    errors.append(f"{engine}/{profile}/{query_id}: {type(exc).__name__}: {exc}")
                    path.with_suffix(".error.txt").write_text(errors[-1] + "\n", encoding="utf-8")
            compose("--profile", f"profile-{profile}", "stop", service_name(engine, profile), check=False)
    manifest = {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "profiles": args.profiles,
        "note": "Plans are executed outside the timed matrix and are diagnostic evidence, not benchmark samples.",
        "errors": errors,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
