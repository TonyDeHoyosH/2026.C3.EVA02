#!/usr/bin/env python3
"""Generate deterministic, streaming synthetic e-commerce orders as NDJSON."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / "data" / "orders.ndjson"
NAMESPACE = uuid.UUID("f64ddc1f-b759-4e99-b044-2026c302e022")
START = datetime(2025, 1, 1, tzinfo=timezone.utc)
DATE_SPAN_DAYS = 730
COUNTRIES = ("MX", "US", "CA", "ES", "CO")
CATEGORIES = ("electronics", "home", "sports", "books", "clothing", "food")
BRANDS = ("Aster", "Nopal", "Northstar", "Sol", "Marea", "Kite")
PAYMENT_METHODS = ("card", "wallet", "transfer", "cash")


def cents(rng: random.Random, low: int, high: int) -> Decimal:
    return Decimal(rng.randint(low, high)) / Decimal(100)


def make_order(index: int, seed: int, rng: random.Random) -> dict:
    order_id = uuid.uuid5(NAMESPACE, f"{seed}:order:{index}")
    stamp = START + timedelta(
        days=rng.randrange(DATE_SPAN_DAYS),
        seconds=rng.randrange(24 * 60 * 60),
    )
    country = rng.choice(COUNTRIES)
    items = []
    subtotal = Decimal("0.00")
    for item_index in range(3):
        qty = rng.randint(1, 5)
        price = cents(rng, 250, 25000)
        subtotal += price * qty
        items.append(
            {
                "sku": f"SKU-{rng.randrange(1000, 999999):06d}",
                "category": rng.choice(CATEGORIES),
                "brand": rng.choice(BRANDS),
                "qty": qty,
                "price": float(price),
                "tax_pct": float(cents(rng, 0, 1600)),
                "discounts": [],
            }
        )
    discount = (subtotal * Decimal(rng.randrange(0, 16)) / Decimal(100)).quantize(Decimal("0.01"))
    tax = ((subtotal - discount) * Decimal("0.16")).quantize(Decimal("0.01"))
    total = (subtotal - discount + tax).quantize(Decimal("0.01"))
    completed = rng.random() < 0.8
    customer_id = uuid.uuid5(NAMESPACE, f"{seed}:customer:{rng.randrange(100000)}")
    transaction_id = uuid.uuid5(NAMESPACE, f"{seed}:transaction:{index}")
    session_id = uuid.uuid5(NAMESPACE, f"{seed}:session:{index}")
    return {
        "order_id": str(order_id),
        "timestamp": stamp.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "customer": {
            "id": str(customer_id),
            "tier": rng.choice(("standard", "silver", "gold", "platinum")),
            "segment": rng.choice(("new", "returning", "business")),
            "geo": {
                "country": country,
                "state": rng.choice(("Chiapas", "Jalisco", "Ontario", "California", "Madrid")),
                "city": rng.choice(("Tuxtla", "Guadalajara", "Toronto", "San Diego", "Madrid")),
                "zip": f"{rng.randrange(10000, 99999)}",
                "coordinates": {"lat": round(rng.uniform(-55, 70), 5), "lon": round(rng.uniform(-120, 150), 5)},
            },
        },
        "items": items,
        "payment": {
            "method": rng.choice(PAYMENT_METHODS),
            "status": "completed" if completed else "cancelled",
            "transaction_id": str(transaction_id),
            "gateway_latency_ms": rng.randint(20, 900),
            "totals": {
                "subtotal": float(subtotal.quantize(Decimal("0.01"))),
                "discount": float(discount),
                "tax": float(tax),
                "total": float(total),
            },
        },
        "metadata": {
            "channel": rng.choice(("web", "mobile", "store")),
            "user_agent": "EVA02-synthetic-client/1.0",
            "session_id": str(session_id),
            "flags": ["synthetic"],
        },
    }


def generate(path: Path, count: int, seed: int) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    q2_matches = 0
    rng = random.Random(seed)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for index in range(count):
            row = make_order(index, seed, rng)
            if row["payment"]["status"] == "completed" and row["timestamp"] >= "2026-01-01T00:00:00Z":
                q2_matches += 1
            line = json.dumps(row, separators=(",", ":"), ensure_ascii=False) + "\n"
            stream.write(line)
            digest.update(line.encode("utf-8"))
    manifest = {
        "path": str(path),
        "records": count,
        "seed": seed,
        "sha256": digest.hexdigest(),
        "items_per_order": 3,
        "q2_matching_orders": q2_matches,
        "q2_selectivity": q2_matches / count if count else 0,
        "timestamp_start_utc": "2025-01-01T00:00:00Z",
        "timestamp_end_exclusive_utc": "2027-01-01T00:00:00Z",
    }
    manifest_path = path.with_suffix(path.suffix + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--count", type=int, default=500_000)
    parser.add_argument("--seed", type=int, default=20261205)
    args = parser.parse_args()
    if args.count <= 0:
        parser.error("--count must be positive")
    print(json.dumps(generate(args.out, args.count, args.seed), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
