CREATE TABLE IF NOT EXISTS orders (
    id uuid PRIMARY KEY,
    data jsonb NOT NULL
);

-- The timestamp is stored as UTC ISO-8601 text in both engines. The B-tree
-- uses the same lexical representation as Q2's date predicate.
CREATE INDEX IF NOT EXISTS idx_orders_timestamp
    ON orders ((data->>'timestamp'));
