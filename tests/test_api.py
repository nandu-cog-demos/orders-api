"""Route tests against a seeded database (python -m scripts.seed_db --scale 0.01).

Partner calls are replaced with fixed responses; skipped when Postgres is unreachable.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import main
from app.db import engine


@pytest.fixture(scope="module")
def client():
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1 from orders limit 1"))
    except Exception:
        pytest.skip("seeded Postgres not available")
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def fake_partners(monkeypatch):
    monkeypatch.setattr(main.partners, "check_inventory", lambda sku, q: {"sku": sku, "available": True})
    monkeypatch.setattr(main.partners, "quote_tax", lambda region, amount, classes: {"tax": "1.00"})
    monkeypatch.setattr(main.partners, "estimate_shipping", lambda region, w: {"cost": "5.00", "days": 3})


def test_get_order(client):
    body = client.get("/orders/1").json()
    assert body["id"] == 1
    assert body["lines"]
    totals = body["totals"]
    assert float(totals["grand_total"]) == pytest.approx(float(totals["net_total"]) + 1.0)


def test_missing_order_is_404(client):
    assert client.get("/orders/999999999").status_code == 404


def test_customer_orders_newest_first(client):
    orders = client.get("/customers/1/orders?limit=5").json()
    dates = [o["created_at"] for o in orders]
    assert dates == sorted(dates, reverse=True)


def test_quote(client):
    resp = client.post("/quotes", json={"customer_id": 1, "items": [{"sku": "SKU-00001", "quantity": 2}]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["estimated_delivery_days"] == 3
    assert float(body["totals"]["shipping"]) == 5.0


def test_unknown_sku_is_422(client):
    resp = client.post("/quotes", json={"customer_id": 1, "items": [{"sku": "NOPE", "quantity": 1}]})
    assert resp.status_code == 422
