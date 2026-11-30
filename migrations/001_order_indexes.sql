-- Indexes for customer order history and SKU lookups.
-- Fresh databases get these from the models (scripts/seed_db.py); run this once on existing ones:
--   psql "$DATABASE_URL" -f migrations/001_order_indexes.sql
-- CONCURRENTLY avoids blocking writes, so run it outside a transaction (psql's default autocommit).
-- The unique index fails if duplicate SKUs exist: check with
--   SELECT sku, count(*) FROM products GROUP BY sku HAVING count(*) > 1;

CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_orders_customer_id_created_at ON orders (customer_id, created_at);

CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS products_sku_key ON products (sku);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'products_sku_key') THEN
        ALTER TABLE products ADD CONSTRAINT products_sku_key UNIQUE USING INDEX products_sku_key;
    END IF;
END $$;
