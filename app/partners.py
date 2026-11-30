"""Clients for partner services: inventory, tax and shipping."""

import asyncio
import os
import ssl
from decimal import Decimal
from ipaddress import ip_address, ip_network
from urllib.request import getproxies, proxy_bypass

import aiohttp
import httpx
from httpx._utils import get_environment_proxies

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

    def __init__(self, max_connections: int, ssl: ssl.SSLContext | bool = True):
        self._max_connections = max_connections
        self._ssl = ssl
        self._session: aiohttp.ClientSession | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self._session is None:
            self._session = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(limit=self._max_connections, ssl=self._ssl),
                cookie_jar=aiohttp.DummyCookieJar(),
                auto_decompress=False,
            )
        timeout = request.extensions.get("timeout", {})
        body = await request.aread()
        try:
            async with self._session.request(
                request.method,
                str(request.url),
                headers=request.headers,
                data=body,
                allow_redirects=False,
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


def _cidr_exclusions(no_proxy: str):
    for entry in no_proxy.split(","):
        if "/" in entry:
            try:
                yield ip_network(entry.strip(), strict=False)
            except ValueError:
                continue


class _CIDRProxyTransport(httpx.AsyncBaseTransport):
    def __init__(self, proxies, networks, *, direct, verify, limits):
        self._direct = direct
        by_url = {
            proxy: httpx.AsyncHTTPTransport(
                verify=verify, limits=limits, proxy=proxy if "://" in proxy else f"http://{proxy}",
            )
            for proxy in set(proxies.values())
        }
        self._by_scheme = {scheme: by_url[proxy] for scheme, proxy in proxies.items()}
        self._transports = (self._direct, *by_url.values())
        self._networks = networks

    def _bypass(self, url: httpx.URL) -> bool:
        try:
            ip = ip_address(url.host)
        except ValueError:
            pass
        else:
            if any(ip in network for network in self._networks):
                return True
        return proxy_bypass(url.host) or proxy_bypass(url.netloc.decode("ascii"))

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        transport = self._by_scheme.get(request.url.scheme)
        if transport is None or self._bypass(request.url):
            transport = self._direct
        return await transport.handle_async_request(request)

    async def aclose(self):
        for transport in self._transports:
            await transport.aclose()


def _partner_tls_context() -> ssl.SSLContext | bool:
    bundle = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE")
    if not bundle:
        return True
    if os.path.isdir(bundle):
        return ssl.create_default_context(capath=bundle)
    return ssl.create_default_context(cafile=bundle)


def create_client() -> httpx.AsyncClient:
    verify = _partner_tls_context()
    limits = httpx.Limits(max_connections=100, max_keepalive_connections=100)
    direct = AiohttpTransport(max_connections=100, ssl=verify)
    proxies = getproxies()
    no_proxy = os.getenv("no_proxy") or os.getenv("NO_PROXY") or proxies.get("no", "")
    networks = tuple(_cidr_exclusions(no_proxy)) if "*" not in (entry.strip() for entry in no_proxy.split(",")) else ()
    routes = {scheme: proxy for scheme in ("http", "https") if (proxy := proxies.get(scheme) or proxies.get("all"))}
    if routes and networks:
        transport = _CIDRProxyTransport(routes, networks, direct=direct, verify=verify, limits=limits)
        mounts = {}
    else:
        # Env proxy routing (HTTP(S)_PROXY, ALL_PROXY, NO_PROXY) is httpx's own: proxied
        # destinations get an httpx proxy transport, everything else goes direct over aiohttp.
        transport = direct
        mounts = {
            pattern: None if proxy is None else httpx.AsyncHTTPTransport(proxy=proxy, verify=verify, limits=limits)
            for pattern, proxy in get_environment_proxies().items()
        }
    return httpx.AsyncClient(
        base_url=PARTNER_BASE_URL,
        timeout=PARTNER_TIMEOUT_S,
        follow_redirects=True,
        transport=transport,
        mounts=mounts,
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
