-- Indexes for customer order history and SKU lookups.
-- Fresh databases get these from the models (scripts/seed_db.py); run this once on existing ones:
--   psql "${DATABASE_URL/+psycopg/}" -f migrations/001_order_indexes.sql
-- CONCURRENTLY avoids blocking writes, so run it outside a transaction (psql's default autocommit).
-- It is safe to rerun; it stops at the first error.

\set ON_ERROR_STOP on

-- A unique index build that fails on duplicates leaves an invalid index behind, so check first.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM products GROUP BY sku HAVING count(*) > 1) THEN
        RAISE EXCEPTION 'duplicate SKUs in products; see SELECT sku, count(*) FROM products GROUP BY sku HAVING count(*) > 1';
    END IF;
END $$;

-- An interrupted concurrent build leaves an invalid index that IF NOT EXISTS would keep, so drop it.
SELECT format('DROP INDEX CONCURRENTLY %I.%I', n.nspname, c.relname)
FROM pg_index i
JOIN pg_class c ON c.oid = i.indexrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE NOT i.indisvalid
  AND n.nspname = current_schema()
  AND c.relname IN ('ix_orders_customer_id_created_at', 'products_sku_key')
\gexec

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_orders_customer_id_created_at ON orders (customer_id, created_at);

CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS products_sku_key ON products (sku);

-- Attaching the constraint takes a brief exclusive lock; fail fast instead of queueing reads
-- behind a long transaction, and rerun.
SET lock_timeout = '2s';
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_sku_key') THEN
        ALTER TABLE products ADD CONSTRAINT products_sku_key UNIQUE USING INDEX products_sku_key;
    END IF;
END $$;
