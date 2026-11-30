"""Clients for partner services: inventory, tax and shipping."""

import asyncio
import json as jsonlib
from decimal import Decimal

import aiohttp
import httpx
from httpx._utils import URLPattern, get_environment_proxies

from app.config import PARTNER_BASE_URL, PARTNER_TIMEOUT_S

_JSON_HEADERS = {"Content-Type": "application/json"}


class PartnerError(Exception):
    """A partner call that did not produce a usable response."""


class PartnerTimeout(PartnerError):
    pass


class PartnerStatusError(PartnerError):
    def __init__(self, status_code: int, path: str):
        super().__init__(f"partner returned {status_code} for {path}")
        self.status_code = status_code


class PartnerResponse:
    __slots__ = ("status_code", "content", "path")

    def __init__(self, status_code: int, content: bytes, path: str):
        self.status_code = status_code
        self.content = content
        self.path = path

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise PartnerStatusError(self.status_code, self.path)

    def json(self):
        return jsonlib.loads(self.content)


def env_proxy(url: str) -> str | None:
    """The proxy httpx would pick for `url` from HTTP(S)_PROXY, ALL_PROXY and NO_PROXY."""
    target = httpx.URL(url)
    for pattern, proxy in sorted(
        ((URLPattern(key), proxy) for key, proxy in get_environment_proxies().items()), key=lambda item: item[0]
    ):
        if pattern.matches(target):
            return proxy
    return None


class PartnerClient:
    """JSON POSTs to the partner services straight over aiohttp.

    Going through httpx (even on an aiohttp transport) cost about a third of the
    app's CPU per request in request building, URL merging and response wrapping.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        base_url: str = PARTNER_BASE_URL,
        timeout_s: float = PARTNER_TIMEOUT_S,
    ):
        self._session = session
        self._base_url = base_url.rstrip("/")
        self._proxy = env_proxy(self._base_url)
        self._timeout = aiohttp.ClientTimeout(total=None, connect=timeout_s, sock_read=timeout_s)
        self._request_slots = asyncio.Semaphore(16)

    async def post(self, path: str, *, json: dict) -> PartnerResponse:
        body = jsonlib.dumps(json, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        async with self._request_slots:
            try:
                async with self._session.post(
                    self._base_url + path,
                    data=body,
                    headers=_JSON_HEADERS,
                    proxy=self._proxy,
                    timeout=self._timeout,
                ) as resp:
                    return PartnerResponse(resp.status, await resp.read(), path)
            except asyncio.TimeoutError as exc:
                raise PartnerTimeout(f"partner request to {path} timed out") from exc
            except aiohttp.ClientError as exc:
                raise PartnerError(f"partner request to {path} failed: {exc}") from exc


def create_client() -> aiohttp.ClientSession:
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(limit=100),
        cookie_jar=aiohttp.DummyCookieJar(),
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
