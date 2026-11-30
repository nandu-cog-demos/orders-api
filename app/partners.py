"""Clients for partner services: inventory, tax and shipping."""

import asyncio
from decimal import Decimal

import httpx

from app.config import PARTNER_BASE_URL, PARTNER_TIMEOUT_S


class PartnerClient:
    def __init__(self, client: httpx.AsyncClient):
        self._client = client
        self._request_slots = asyncio.Semaphore(16)

    async def post(self, path: str, *, json: dict) -> httpx.Response:
        async with self._request_slots:
            return await self._client.post(path, json=json)


def create_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=PARTNER_BASE_URL,
        timeout=PARTNER_TIMEOUT_S,
        follow_redirects=True,
        limits=httpx.Limits(max_connections=100, max_keepalive_connections=100),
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
