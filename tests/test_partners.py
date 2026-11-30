import asyncio

import httpx
import pytest

from app.partners import PartnerClient, check_inventory_batch


def test_partner_client_limits_concurrent_transport_requests():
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

        async with httpx.AsyncClient(base_url="http://partners", transport=httpx.MockTransport(handler)) as http:
            client = PartnerClient(http)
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
        async with httpx.AsyncClient(base_url="http://partners", transport=httpx.MockTransport(handler)) as http:
            with pytest.raises(ValueError, match="Inventory batch response SKUs do not match"):
                await check_inventory_batch(PartnerClient(http), [("A", 1), ("B", 1), ("A", 2)])

    asyncio.run(run())


def test_aiohttp_transport_round_trips_and_times_out():
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from app.partners import AiohttpTransport

    async def tax(request):
        body = await request.json()
        return web.json_response({"tax": body["amount"]}, status=201)

    async def moved(request):
        raise web.HTTPPermanentRedirect("/tax/quote", headers={"Set-Cookie": "session=1"})

    async def slow(request):
        await asyncio.sleep(1)
        return web.json_response({})

    async def run():
        app = web.Application()
        app.router.add_post("/tax/quote", tax)
        app.router.add_post("/moved", moved)
        app.router.add_post("/slow", slow)
        async with TestServer(app) as server:
            base = str(server.make_url(""))
            async with httpx.AsyncClient(base_url=base, timeout=0.2, transport=AiohttpTransport(4)) as http:
                resp = await PartnerClient(http).post("/tax/quote", json={"amount": "1.50"})
                assert resp.status_code == 201
                assert resp.json() == {"tax": "1.50"}
                redirected = await http.post("/moved", json={"amount": "2.25"}, follow_redirects=True)
                assert redirected.json() == {"tax": "2.25"}
                with pytest.raises(httpx.TimeoutException):
                    await http.post("/slow", json={})

    asyncio.run(run())


def test_aiohttp_transport_uses_env_proxy_unless_bypassed(monkeypatch):
    from app.partners import AiohttpTransport

    monkeypatch.setenv("HTTP_PROXY", "http://proxy.internal:3128")
    monkeypatch.setenv("NO_PROXY", "bypass.internal")
    transport = AiohttpTransport(4)
    proxy, _ = transport._proxy_for(httpx.URL("http://partners.internal/tax/quote"))
    assert str(proxy) == "http://proxy.internal:3128"
    assert transport._proxy_for(httpx.URL("http://bypass.internal/tax/quote")) == (None, None)
