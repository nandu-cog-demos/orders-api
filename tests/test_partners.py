import asyncio

import httpcore
import httpx
import pytest
from partner_mocks import MockPartnerSession

from app import partners
from app.partners import PartnerClient, check_inventory_batch


def test_partner_client_limits_concurrent_requests():
    async def run():
        saturated = asyncio.Event()
        release = asyncio.Event()
        entered = 0

        async def handler(request):
            nonlocal entered
            entered += 1
            if entered == 16:
                saturated.set()
            await release.wait()
            return httpx.Response(200)

        client = PartnerClient(MockPartnerSession(handler), base_url="http://partners")
        calls = [asyncio.create_task(client.post("/inventory/batch", json={})) for _ in range(32)]
        try:
            await asyncio.wait_for(saturated.wait(), timeout=2)
            assert entered == 16
        finally:
            release.set()
            responses = await asyncio.gather(*calls)

        assert entered == 32
        assert all(response.status_code == 200 for response in responses)

    asyncio.run(run())


@pytest.mark.parametrize("response_skus", [("B", "A", "A"), ("A", "B")])
def test_inventory_batch_rejects_mismatched_sku_sequence(response_skus):
    def handler(request):
        return httpx.Response(200, json={"items": [{"sku": sku, "available": True} for sku in response_skus]})

    async def run():
        client = PartnerClient(MockPartnerSession(handler), base_url="http://partners")
        with pytest.raises(ValueError, match="Inventory batch response SKUs do not match"):
            await check_inventory_batch(client, [("A", 1), ("B", 1), ("A", 2)])

    asyncio.run(run())


def test_partner_client_round_trips_redirects_and_times_out():
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    async def tax(request):
        assert request.content_type == "application/json"
        body = await request.json()
        return web.json_response({"tax": body["amount"]}, status=201)

    async def moved(request):
        raise web.HTTPPermanentRedirect("/tax/quote", headers={"Set-Cookie": "session=1"})

    async def missing(request):
        return web.json_response({}, status=503)

    async def slow(request):
        await asyncio.sleep(1)
        return web.json_response({})

    async def run():
        app = web.Application()
        app.router.add_post("/tax/quote", tax)
        app.router.add_post("/moved", moved)
        app.router.add_post("/missing", missing)
        app.router.add_post("/slow", slow)
        async with TestServer(app) as server, partners.create_client() as session:
            client = PartnerClient(session, base_url=str(server.make_url("")), timeout_s=0.2)
            resp = await client.post("/tax/quote", json={"amount": "1.50"})
            assert resp.status_code == 201
            assert resp.json() == {"tax": "1.50"}
            redirected = await client.post("/moved", json={"amount": "2.25"})
            assert redirected.json() == {"tax": "2.25"}
            assert len(session.cookie_jar) == 0
            with pytest.raises(partners.PartnerStatusError):
                (await client.post("/missing", json={})).raise_for_status()
            with pytest.raises(partners.PartnerTimeout):
                await client.post("/slow", json={})

    asyncio.run(run())


def test_partner_client_reports_unreachable_partner():
    async def run():
        async with partners.create_client() as session:
            client = PartnerClient(session, base_url="http://127.0.0.1:9", timeout_s=0.5)
            with pytest.raises(partners.PartnerError):
                await client.post("/tax/quote", json={})

    asyncio.run(run())


@pytest.mark.parametrize(
    ("env", "url", "proxy"),
    [
        ({"HTTP_PROXY": "http://proxy.internal:3128"}, "http://partners.internal", "http://proxy.internal:3128"),
        ({"ALL_PROXY": "http://proxy.internal:3128"}, "http://partners.internal", "http://proxy.internal:3128"),
        ({"HTTPS_PROXY": "https://proxy.internal:3128"}, "https://partners.internal", "https://proxy.internal:3128"),
        ({"HTTPS_PROXY": "https://proxy.internal:3128"}, "http://partners.internal", None),
        ({"HTTP_PROXY": "http://proxy.internal:3128", "NO_PROXY": "bypass.internal"}, "http://bypass.internal", None),
        ({"HTTP_PROXY": "http://proxy.internal:3128", "NO_PROXY": "bypass.internal:9000"}, "http://bypass.internal:9000", None),
        ({}, "http://partners.internal", None),
    ],
)
def test_partner_client_uses_env_proxies_like_httpx(monkeypatch, env, url, proxy):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert partners.env_proxy(url) == proxy
    selected = httpx.AsyncClient(base_url=url)._transport_for_url(httpx.URL(url))
    assert (proxy is not None) == isinstance(selected._pool, httpcore.AsyncHTTPProxy)
