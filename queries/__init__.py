"""Canonical workload definitions shared by the runner and plan capture."""

MONGO_Q1 = [
    {"$unwind": "$items"},
    {"$match": {"items.price": {"$gt": 50}}},
    {"$group": {
        "_id": {"country": "$customer.geo.country", "category": "$items.category"},
        "total_revenue": {"$sum": {"$multiply": ["$items.qty", "$items.price"]}},
        "avg_revenue": {"$avg": {"$multiply": ["$items.qty", "$items.price"]}},
        "count": {"$sum": 1},
    }},
    {"$sort": {"_id.country": 1, "_id.category": 1}},
]

MONGO_Q2 = [
    {"$match": {
        "payment.status": "completed",
        "timestamp": {"$gte": "2026-01-01T00:00:00Z"},
    }},
    # Explicit tie-break keeps the Top-1000 reproducible when totals are equal.
    {"$sort": {"payment.totals.total": -1, "order_id": 1}},
    {"$limit": 1000},
    {"$project": {
        "_id": 0,
        "order_id": 1,
        "customer.id": 1,
        "payment.totals.total": 1,
    }},
]

POSTGRES_Q1 = """
SELECT
    data->'customer'->'geo'->>'country' AS country,
    item->>'category' AS category,
    SUM((item->>'qty')::numeric * (item->>'price')::numeric) AS total_revenue,
    AVG((item->>'qty')::numeric * (item->>'price')::numeric) AS avg_revenue,
    COUNT(*) AS count
FROM orders
CROSS JOIN LATERAL jsonb_array_elements(data->'items') AS elements(item)
WHERE (item->>'price')::numeric > 50
GROUP BY 1, 2
ORDER BY 1, 2
""".strip()

POSTGRES_Q2 = """
SELECT
    data->>'order_id' AS order_id,
    data->'customer'->>'id' AS customer_id,
    (data->'payment'->'totals'->>'total')::numeric AS final_total
FROM orders
WHERE data->'payment'->>'status' = 'completed'
  AND data->>'timestamp' >= '2026-01-01T00:00:00Z'
ORDER BY (data->'payment'->'totals'->>'total')::numeric DESC,
         data->>'order_id' ASC
LIMIT 1000
""".strip()

QUERY_IDS = {
    "mongodb": ("Q1", "Q2_DISK_OFF", "Q2_DISK_ON"),
    "postgresql": ("Q1", "Q2_WM4MB", "Q2_WM64MB"),
}


def postgres_sql(query_id: str) -> str:
    return POSTGRES_Q1 if query_id == "Q1" else POSTGRES_Q2


def mongo_pipeline(query_id: str):
    return MONGO_Q1 if query_id == "Q1" else MONGO_Q2
