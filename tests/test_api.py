"""Route tests against a seeded database (python -m scripts.seed_db --scale 0.01).

Partner calls use a mock transport; skipped when Postgres is unreachable.
"""

import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app import main
from app.db import engine


@pytest.fixture(scope="module")
def seeded_db():
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1 from orders limit 1"))
    except Exception:
        pytest.skip("seeded Postgres not available")


def _partner_response(request):
    if request.url.path == "/inventory/batch":
        items = json.loads(request.content)["items"]
        return httpx.Response(200, json={"items": [
            {"sku": item["sku"], "available": item["quantity"] < 5} for item in items
        ]})
    if request.url.path == "/tax/quote":
        return httpx.Response(200, json={"tax": "1.00"})
    if request.url.path == "/shipping/estimate":
        return httpx.Response(200, json={"cost": "5.00", "days": 3})
    raise AssertionError(f"Unexpected partner request: {request.url}")


def _mock_partner_client(monkeypatch, handler):
    monkeypatch.setattr(main.partners, "create_client", lambda: httpx.AsyncClient(
        base_url="http://partners", transport=httpx.MockTransport(handler),
    ))


@pytest.fixture
def fake_partners(monkeypatch, isolated_pricing_rules):
    _mock_partner_client(monkeypatch, _partner_response)


@pytest.fixture
def client(seeded_db, fake_partners):
    with TestClient(main.app) as client:
        yield client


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


@pytest.mark.parametrize("path,expected_paths", [
    ("/orders/1", {"/inventory/batch", "/tax/quote"}),
    ("/quotes", {"/inventory/batch", "/tax/quote", "/shipping/estimate"}),
])
def test_partner_requests_overlap_and_batch_inventory(seeded_db, monkeypatch, path, expected_paths):
    received = {}
    all_started = None

    async def wait_for_partners(request):
        nonlocal all_started
        if all_started is None:
            all_started = asyncio.Event()
        assert request.method == "POST"
        partner_path = request.url.path
        assert partner_path in expected_paths and partner_path not in received
        received[partner_path] = json.loads(request.content)
        if received.keys() == expected_paths:
            all_started.set()
        await asyncio.wait_for(all_started.wait(), timeout=2)
        return _partner_response(request)

    _mock_partner_client(monkeypatch, wait_for_partners)
    with TestClient(main.app) as client:
        if path == "/quotes":
            items = [{"sku": "SKU-00001", "quantity": 2}, {"sku": "SKU-00001", "quantity": 5}]
            resp = client.post(path, json={"customer_id": 1, "items": items})
            assert received["/inventory/batch"]["items"] == items
        else:
            resp = client.get(path)

    assert resp.status_code == 200
    lines = resp.json()["lines"]
    assert lines
    assert received["/inventory/batch"]["items"] == [
        {"sku": line["sku"], "quantity": line["quantity"]} for line in lines
    ]
    assert [line["in_stock"] for line in lines] == [line["quantity"] < 5 for line in lines]


def test_partner_http_failure_is_not_a_successful_order(seeded_db, monkeypatch):
    def unavailable_inventory(request):
        if request.url.path == "/inventory/batch":
            return httpx.Response(503)
        return _partner_response(request)

    _mock_partner_client(monkeypatch, unavailable_inventory)
    with TestClient(main.app, raise_server_exceptions=False) as client:
        assert client.get("/orders/1").status_code == 500


@pytest.fixture
def query_count():
    from sqlalchemy import event

    counter = {"n": 0}

    def _count(*_):
        counter["n"] += 1

    event.listen(engine, "before_cursor_execute", _count)
    yield counter
    event.remove(engine, "before_cursor_execute", _count)


def test_order_graph_loads_in_constant_queries(client, query_count):
    # order + customer, items + products + categories, promotions, volume tiers
    for order_id in (1, 2, 3):
        query_count["n"] = 0
        assert client.get(f"/orders/{order_id}").status_code == 200
        assert query_count["n"] <= 4


def test_customer_orders_load_items_in_one_query(client, query_count):
    assert client.get("/customers/1/orders?limit=10").status_code == 200
    assert query_count["n"] <= 3


def test_quote_looks_up_skus_in_one_query(client, query_count):
    items = [{"sku": f"SKU-{i:05d}", "quantity": 1} for i in range(1, 6)]
    assert client.post("/quotes", json={"customer_id": 1, "items": items}).status_code == 200
    assert query_count["n"] <= 4


def test_order_and_quote_share_cached_pricing_rules(client, monkeypatch):
    monkeypatch.setattr(main.catalog, "PRICING_RULES_TTL_S", 30)
    loads = []
    load_rules = main.catalog._load_rules

    def track_load(session):
        loads.append(None)
        return load_rules(session)

    monkeypatch.setattr(main.catalog, "_load_rules", track_load)
    quote_request = {"customer_id": 1, "items": [{"sku": "SKU-00001", "quantity": 10}]}

    cold_order = client.get("/orders/1")
    main.catalog.invalidate_pricing_rules()
    cold_quote = client.post("/quotes", json=quote_request)
    warm_order = client.get("/orders/1")
    warm_quote = client.post("/quotes", json=quote_request)

    assert cold_order.status_code == warm_order.status_code == 200
    assert cold_quote.status_code == warm_quote.status_code == 200
    assert warm_order.json() == cold_order.json()
    assert warm_quote.json() == cold_quote.json()
    assert len(loads) == 2


def test_negative_history_limit(client):
    assert client.get("/customers/999999999/orders?limit=-1").status_code == 404
    resp = client.get("/customers/1/orders?limit=-1")
    assert resp.status_code == 200 and resp.json() == []
