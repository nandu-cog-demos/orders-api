import asyncio
import ssl

import httpx
import pytest

from app import partners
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


def test_cidr_proxy_bypass_is_checked_for_each_destination(monkeypatch):
    monkeypatch.setenv("http_proxy", "proxy.example:8080")
    monkeypatch.setenv("all_proxy", "http://fallback.example:8080")
    monkeypatch.delenv("https_proxy", raising=False)
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.setenv("no_proxy", "10.0.0.0/8, partner.example, ::1")
    monkeypatch.setenv("NO_PROXY", "192.0.2.0/24")
    monkeypatch.setattr(partners, "PARTNER_BASE_URL", "http://10.1.2.3")
    routed = []
    closed = []

    class Transport(httpx.MockTransport):
        def __init__(self, *, proxy=None, **options):
            self.proxy = proxy
            super().__init__(self.respond)

        def respond(self, request):
            routed.append((request.url.host, self.proxy))
            if request.url.path == "/redirect":
                return httpx.Response(307, headers={"Location": "http://192.0.2.4/final"})
            return httpx.Response(200)

        async def aclose(self):
            closed.append(self.proxy)

    monkeypatch.setattr(partners.httpx, "AsyncHTTPTransport", Transport)

    async def run():
        async with partners.create_client() as client:
            for url in ("/redirect", "http://partner.example/", "http://[::1]/", "https://203.0.113.1/"):
                assert (await client.post(url)).status_code == 200

    asyncio.run(run())
    assert routed == [
        ("10.1.2.3", None),
        ("192.0.2.4", "http://proxy.example:8080"),
        ("partner.example", None),
        ("::1", None),
        ("203.0.113.1", "http://fallback.example:8080"),
    ]
    assert set(closed) == {None, "http://proxy.example:8080", "http://fallback.example:8080"}


@pytest.mark.parametrize(("requests_bundle", "curl_bundle", "expected"), [
    ("requests.pem", "curl.pem", "requests.pem"),
    ("", "curl.pem", "curl.pem"),
    (None, None, "httpx.pem"),
])
def test_partner_ca_bundle_precedence(monkeypatch, requests_bundle, curl_bundle, expected):
    for name, value in (("REQUESTS_CA_BUNDLE", requests_bundle), ("CURL_CA_BUNDLE", curl_bundle)):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
    monkeypatch.setenv("SSL_CERT_FILE", "httpx.pem")
    monkeypatch.setattr(partners, "getproxies", lambda: {})
    loaded = []

    def create_context(*, cafile):
        loaded.append(cafile)
        return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    monkeypatch.setattr(ssl, "create_default_context", create_context)

    async def run():
        async with partners.create_client():
            pass

    asyncio.run(run())
    assert loaded and set(loaded) == {expected}
