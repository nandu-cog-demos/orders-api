"""Clients for partner services: inventory, tax and shipping."""

import asyncio
from decimal import Decimal

import aiohttp
import httpx
from aiohttp.helpers import get_env_proxy_for_url
from yarl import URL

from app.config import PARTNER_BASE_URL, PARTNER_TIMEOUT_S


class PartnerClient:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client
        self._request_slots = asyncio.Semaphore(16)

    async def post(self, path: str, *, json: dict) -> httpx.Response:
        async with self._request_slots:
            return await self._client.post(path, json=json)


class AiohttpTransport(httpx.AsyncBaseTransport):
    """httpx transport on aiohttp's connection pool and C HTTP parser.

    httpcore's pure-Python pool and h11 parser cost about twice the CPU per partner
    call; the httpx client API (and its mock transport in tests) stays the same.
    """

    def __init__(self, max_connections: int):
        self._max_connections = max_connections
        self._session: aiohttp.ClientSession | None = None
        self._proxies: dict[tuple, tuple] = {}

    def _proxy_for(self, url: httpx.URL) -> tuple:
        # Env proxies resolved once per origin; aiohttp's trust_env re-reads env and netrc per request.
        key = (url.scheme, url.host, url.port)
        if key not in self._proxies:
            try:
                self._proxies[key] = get_env_proxy_for_url(URL(str(url)))
            except LookupError:
                self._proxies[key] = (None, None)
        return self._proxies[key]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=self._max_connections),
                cookie_jar=aiohttp.DummyCookieJar(),
                auto_decompress=False,
            )
        timeout = request.extensions.get("timeout", {})
        body = await request.aread()
        proxy, proxy_auth = self._proxy_for(request.url)
        try:
            async with self._session.request(
                request.method,
                str(request.url),
                headers=request.headers,
                data=body,
                allow_redirects=False,
                proxy=proxy,
                proxy_auth=proxy_auth,
                timeout=aiohttp.ClientTimeout(
                    total=None, connect=timeout.get("connect"), sock_read=timeout.get("read")
                ),
            ) as resp:
                content = await resp.read()
        except asyncio.TimeoutError as exc:
            raise httpx.ReadTimeout(str(exc) or "partner request timed out", request=request) from exc
        except aiohttp.ClientError as exc:
            raise httpx.TransportError(str(exc), request=request) from exc
        return httpx.Response(resp.status, headers=resp.raw_headers, content=content, request=request)

    async def aclose(self) -> None:
        if self._session is not None:
            await self._session.close()


def create_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=PARTNER_BASE_URL,
        timeout=PARTNER_TIMEOUT_S,
        follow_redirects=True,
        transport=AiohttpTransport(max_connections=100),
    )


async def check_inventory_batch(client: PartnerClient, items: list[tuple[str, int]]) -> list[bool]:
    if not items:
        return []
    resp = await client.post(
        "/inventory/batch",
        json={"items": [{"sku": sku, "quantity": quantity} for sku, quantity in items]},
    )
    resp.raise_for_status()
    stock = resp.json()["items"]
    if [item.get("sku") for item in stock] != [sku for sku, _ in items]:
        raise ValueError("Inventory batch response SKUs do not match the requested SKU sequence")
    return [item["available"] for item in stock]


async def quote_tax(client: PartnerClient, region: str, amount: Decimal, tax_classes: list[str]) -> dict:
    resp = await client.post(
        "/tax/quote",
        json={"region": region, "amount": str(amount), "tax_classes": tax_classes},
    )
    resp.raise_for_status()
    return resp.json()


async def estimate_shipping(client: PartnerClient, region: str, weight_kg: Decimal) -> dict:
    resp = await client.post(
        "/shipping/estimate",
        json={"region": region, "weight_kg": str(weight_kg)},
    )
    resp.raise_for_status()
    return resp.json()
