"""Clients for partner services: inventory, tax and shipping."""

import asyncio
import os
import ssl
from decimal import Decimal
from ipaddress import ip_address, ip_network
from urllib.request import getproxies, proxy_bypass

import httpx

from app.config import PARTNER_BASE_URL, PARTNER_TIMEOUT_S


class PartnerClient:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client
        self._request_slots = asyncio.Semaphore(16)

    async def post(self, path: str, *, json: dict) -> httpx.Response:
        async with self._request_slots:
            return await self._client.post(path, json=json)


def _cidr_exclusions(no_proxy: str):
    for entry in no_proxy.split(","):
        if "/" in entry:
            try:
                yield ip_network(entry.strip(), strict=False)
            except ValueError:
                continue


class _CIDRProxyTransport(httpx.AsyncBaseTransport):
    def __init__(self, proxies, networks, *, verify, limits):
        self._direct = httpx.AsyncHTTPTransport(verify=verify, limits=limits)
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
    proxies = getproxies()
    no_proxy = os.getenv("no_proxy") or os.getenv("NO_PROXY") or proxies.get("no", "")
    networks = tuple(_cidr_exclusions(no_proxy)) if "*" not in (entry.strip() for entry in no_proxy.split(",")) else ()
    routes = {scheme: proxy for scheme in ("http", "https") if (proxy := proxies.get(scheme) or proxies.get("all"))}
    transport = _CIDRProxyTransport(routes, networks, verify=verify, limits=limits) if routes and networks else None
    return httpx.AsyncClient(
        base_url=PARTNER_BASE_URL,
        timeout=PARTNER_TIMEOUT_S,
        follow_redirects=True,
        verify=verify,
        limits=limits,
        transport=transport,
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
