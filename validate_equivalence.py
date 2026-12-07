#!/usr/bin/env python3
"""Compare Q1 groups and Q2 Top-1000 results across the profile-A databases."""

from __future__ import annotations

import argparse
import json
import os
from decimal import Decimal
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from pymongo import MongoClient

from queries import MONGO_Q1, MONGO_Q2, POSTGRES_Q1, POSTGRES_Q2

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")


def pg_connection(profile: str):
    ports = {"a": 5434, "b": 5435, "c": 5436}
    return psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv(f"POSTGRES_{profile.upper()}_PORT", ports[profile])),
        dbname=os.getenv("POSTGRES_DB", "benchmark"),
        user=os.getenv("POSTGRES_USER", "benchmark"),
        password=os.environ["POSTGRES_PASSWORD"],
    )


def normalized_decimal(value):
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("a", "b", "c"), default="a")
    args = parser.parse_args()
    mongo_ports = {"a": 27018, "b": 27019, "c": 27020}
    mport = int(os.getenv(f"MONGO_{args.profile.upper()}_PORT", mongo_ports[args.profile]))
    client = MongoClient(f"mongodb://127.0.0.1:{mport}/", serverSelectionTimeoutMS=5000)
    try:
        collection = client[os.getenv("MONGO_DB", "benchmark")]["orders"]
        q1_mongo = {
            (row["_id"]["country"], row["_id"]["category"]): (
                normalized_decimal(row["total_revenue"]),
                normalized_decimal(row["avg_revenue"]),
                int(row["count"]),
            )
            for row in collection.aggregate(MONGO_Q1)
        }
        q2_mongo = [
            (row["order_id"], row["customer"]["id"], normalized_decimal(row["payment"]["totals"]["total"]))
            for row in collection.aggregate(MONGO_Q2, allowDiskUse=True)
        ]
    finally:
        client.close()
    with pg_connection(args.profile) as conn:
        with conn.cursor() as cur:
            cur.execute(POSTGRES_Q1)
            q1_pg = {
                (country, category): (normalized_decimal(total), normalized_decimal(avg), int(count))
                for country, category, total, avg, count in cur.fetchall()
            }
            cur.execute("SET work_mem='64MB'")
            cur.execute(POSTGRES_Q2)
            q2_pg = [
                (order_id, customer_id, normalized_decimal(total))
                for order_id, customer_id, total in cur.fetchall()
            ]
    if q1_mongo != q1_pg:
        raise SystemExit("Q1 differs between MongoDB and PostgreSQL")
    if q2_mongo != q2_pg:
        raise SystemExit("Q2 Top-1000 differs between MongoDB and PostgreSQL")
    print(json.dumps({"profile": args.profile, "q1_groups": len(q1_mongo), "q2_rows": len(q2_mongo), "equivalent": True}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
