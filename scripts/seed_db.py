"""Create the schema and load a deterministic, production-shaped dataset.

Usage: python -m scripts.seed_db [--scale 1.0]
Scale 1.0 is ~ the size of the production replica snapshot we benchmark against.
"""

import argparse
import io
import random
from datetime import date, datetime, timedelta

import psycopg

from app.config import DATABASE_URL
from app.db import Base, engine
from app import models  # noqa: F401  (registers tables)

TIERS = ["standard"] * 6 + ["silver"] * 3 + ["gold"] * 2 + ["platinum"]
REGIONS = ["US"] * 6 + ["CA", "EU", "EU", "UK", "APAC"]
STATUSES = ["delivered"] * 7 + ["shipped", "processing", "cancelled"]
TAX_CLASSES = ["standard", "standard", "standard", "reduced", "exempt"]
NOUNS = ["Bracket", "Valve", "Sensor", "Bearing", "Cable", "Filter", "Gasket", "Pump", "Relay", "Switch"]
ADJ = ["Heavy-duty", "Compact", "Industrial", "Marine", "Precision", "High-temp", "Low-profile", "Sealed"]


def _copy(cur, table: str, columns: list[str], rows):
    buf = io.StringIO()
    for row in rows:
        buf.write("\t".join("\\N" if v is None else str(v) for v in row) + "\n")
    buf.seek(0)
    with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
        while chunk := buf.read(1 << 20):
            copy.write(chunk)


def seed(scale: float) -> None:
    rng = random.Random(42)
    n_categories = 40
    n_products = int(4000 * scale)
    n_customers = int(20000 * scale)
    n_orders = int(200000 * scale)
    # Dates are relative to today so promotion windows stay the same size on every run.
    now = datetime.combine(date.today(), datetime.min.time())

    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    dsn = DATABASE_URL.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(dsn) as conn, conn.cursor() as cur:
        _copy(cur, "categories", ["id", "name", "tax_class"],
              ((i, f"Category {i:02d}", rng.choice(TAX_CLASSES)) for i in range(1, n_categories + 1)))

        products = []
        for i in range(1, n_products + 1):
            price = round(rng.lognormvariate(3.3, 0.9), 2) + 0.99
            products.append((i, f"SKU-{i:05d}", f"{rng.choice(ADJ)} {rng.choice(NOUNS)} {i}",
                             rng.randint(1, n_categories), f"{price:.2f}", f"{rng.uniform(0.05, 25):.3f}"))
        _copy(cur, "products", ["id", "sku", "name", "category_id", "base_price", "weight_kg"], products)

        _copy(cur, "customers", ["id", "email", "name", "tier", "region", "created_at"],
              ((i, f"buyer{i}@example.com", f"Customer {i}", rng.choice(TIERS), rng.choice(REGIONS),
                now - timedelta(days=rng.randint(30, 2000))) for i in range(1, n_customers + 1)))

        orders, items = [], []
        item_id = 1
        # Order ids grow with created_at, as they do in production.
        minutes_ago = sorted((rng.randint(0, 60 * 24 * 365) for _ in range(n_orders)), reverse=True)
        for oid in range(1, n_orders + 1):
            # Skewed: a minority of B2B customers place most orders.
            cid = int(n_customers * (rng.random() ** 2)) + 1
            orders.append((oid, cid, rng.choice(STATUSES), "USD", rng.choice(REGIONS),
                           now - timedelta(minutes=minutes_ago[oid - 1])))
            for _ in range(rng.choice([1, 2, 3, 3, 4, 4, 5, 6, 8])):
                pid = rng.randint(1, n_products)
                items.append((item_id, oid, pid, rng.choice([1, 1, 2, 3, 5, 10, 25, 50]), products[pid - 1][4]))
                item_id += 1
        _copy(cur, "orders", ["id", "customer_id", "status", "currency", "shipping_region", "created_at"], orders)
        _copy(cur, "order_items", ["id", "order_id", "product_id", "quantity", "unit_price"], items)

        promos = []
        for i in range(1, 401):
            starts = now - timedelta(days=rng.randint(0, 120))
            ends = now + timedelta(days=rng.randint(-30, 400))
            stackable = rng.random() < 0.45
            promos.append((
                i,
                f"PROMO{i:03d}" if rng.random() < 0.25 else None,
                rng.randint(1, n_categories) if rng.random() < 0.7 else None,
                rng.choice([1, 1, 2, 5, 10, 25]),
                rng.choice(TIERS),
                f"{rng.choice([0.5, 1, 1.5, 2, 3]) if stackable else rng.choice([0, 2, 5, 7.5, 10, 15]):.2f}",
                f"{0 if stackable else rng.choice([0, 0, 0.5, 1, 2.5]):.2f}",
                stackable,
                rng.random() < 0.9,
                starts,
                ends,
            ))
        _copy(cur, "promotions", ["id", "code", "category_id", "min_quantity", "min_tier", "percent_off",
                                  "amount_off", "stackable", "active", "starts_at", "ends_at"], promos)

        tiers, tid = [], 1
        for cat in range(1, n_categories + 1):
            for min_q, pct in ((10, 2), (25, 4), (50, 6), (100, 9)):
                tiers.append((tid, cat, min_q, f"{pct:.2f}"))
                tid += 1
        _copy(cur, "volume_tiers", ["id", "category_id", "min_quantity", "percent_off"], tiers)
        conn.commit()
        cur.execute("ANALYZE")

    print(f"seeded {n_customers} customers, {n_products} products, {n_orders} orders, {item_id - 1} order items")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", type=float, default=1.0)
    seed(parser.parse_args().scale)
