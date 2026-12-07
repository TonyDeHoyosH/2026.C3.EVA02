#!/usr/bin/env python3
"""Load the same NDJSON corpus into the selected profile's MongoDB or PostgreSQL."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb
from pymongo import MongoClient, InsertOne

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
PORTS = {
    profile: (
        int(os.getenv(f"MONGO_{profile.upper()}_PORT", mongo_default)),
        int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", postgres_default)),
    )
    for profile, mongo_default, postgres_default in (
        ("a", 27018, 5434), ("b", 27019, 5435), ("c", 27020, 5436)
    )
}
BATCH_SIZE = 1000


def source_rows(path: Path):
    with path.open("r", encoding="utf-8") as stream:
        for line_no, line in enumerate(stream, start=1):
            try:
                doc = json.loads(line)
                yield uuid.UUID(doc["order_id"]), doc
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                raise ValueError(f"Invalid dataset row {line_no}: {exc}") from exc


def load_mongodb(path: Path, profile: str, expected: int, force: bool = False) -> int:
    mongo_port = PORTS[profile][0]
    client = MongoClient(
        os.getenv("MONGO_URI", f"mongodb://127.0.0.1:{mongo_port}/"),
        serverSelectionTimeoutMS=5000,
    )
    try:
        db = client[os.getenv("MONGO_DB", "benchmark")]
        coll = db["orders"]
        existing = coll.count_documents({})
        if existing == expected and not force:
            coll.create_index([("timestamp", 1)], name="idx_orders_timestamp")
            coll.create_index([("order_id", 1)], name="idx_orders_order_id")
            return existing
        if existing and not force:
            raise RuntimeError(f"MongoDB already contains {existing} orders; use --force to replace this project's benchmark data")
        if force:
            coll.drop()
        batch = []
        inserted = 0
        for _, doc in source_rows(path):
            batch.append(InsertOne(doc))
            if len(batch) >= BATCH_SIZE:
                coll.bulk_write(batch, ordered=False)
                inserted += len(batch)
                batch.clear()
        if batch:
            coll.bulk_write(batch, ordered=False)
            inserted += len(batch)
        coll.create_index([("timestamp", 1)], name="idx_orders_timestamp")
        coll.create_index([("order_id", 1)], name="idx_orders_order_id")
        count = coll.count_documents({})
        if count != expected or inserted != expected:
            raise RuntimeError(f"MongoDB count mismatch: inserted={inserted}, count={count}, expected={expected}")
        return count
    finally:
        client.close()


def load_postgresql(path: Path, profile: str, expected: int, force: bool = False) -> int:
    pg_port = PORTS[profile][1]
    conn = psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", pg_port)),
        dbname=os.getenv("POSTGRES_DB", "benchmark"),
        user=os.getenv("POSTGRES_USER", "benchmark"),
        password=os.environ["POSTGRES_PASSWORD"],
        autocommit=False,
    )
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('public.orders')")
            table_exists = cur.fetchone()[0] is not None
            if table_exists:
                cur.execute("SELECT count(*) FROM orders")
                existing = cur.fetchone()[0]
                if existing == expected and not force:
                    cur.execute("CREATE INDEX IF NOT EXISTS idx_orders_timestamp ON orders ((data->>'timestamp'))")
                    conn.commit()
                    return existing
                if existing and not force:
                    raise RuntimeError(f"PostgreSQL already contains {existing} orders; use --force to replace this project's benchmark data")
                if force or existing == 0:
                    cur.execute("DROP TABLE IF EXISTS orders")
            elif force:
                cur.execute("DROP TABLE IF EXISTS orders")
            cur.execute(
                "CREATE TABLE orders (id uuid PRIMARY KEY, data jsonb NOT NULL)"
            )
            with cur.copy("COPY orders (id, data) FROM STDIN") as copy:
                for order_id, doc in source_rows(path):
                    copy.write_row((order_id, Jsonb(doc)))
            cur.execute("CREATE INDEX idx_orders_timestamp ON orders ((data->>'timestamp'))")
            cur.execute("SELECT count(*) FROM orders")
            count = cur.fetchone()[0]
        conn.commit()
        if count != expected:
            raise RuntimeError(f"PostgreSQL count mismatch: count={count}, expected={expected}")
        return count
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", choices=("mongodb", "postgresql"), required=True)
    parser.add_argument("--profile", choices=("a", "b", "c"), required=True)
    parser.add_argument("--dataset", type=Path, default=Path(os.getenv("DATASET_PATH", "data/orders.ndjson")))
    parser.add_argument("--expected", type=int, default=int(os.getenv("DATASET_COUNT", "500000")))
    parser.add_argument("--force", action="store_true", help="drop and reload this profile's benchmark collection/table")
    args = parser.parse_args()
    path = args.dataset if args.dataset.is_absolute() else ROOT / args.dataset
    if not path.is_file():
        parser.error(f"Dataset not found: {path}. Run synthetic_data_generator.py first.")
    count = load_mongodb(path, args.profile, args.expected, args.force) if args.engine == "mongodb" else load_postgresql(path, args.profile, args.expected, args.force)
    print(json.dumps({"engine": args.engine, "profile": args.profile, "records": count, "dataset": str(path)}))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"load_data: {exc}", file=sys.stderr)
        raise SystemExit(1)
