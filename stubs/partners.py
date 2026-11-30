"""Stand-ins for the external inventory, tax and shipping providers.

Latencies match what the real providers return at p50 in production
(see docs/PERFORMANCE.md). Run with: uvicorn stubs.partners:app --port 9000
"""

import asyncio
import hashlib
import os
from decimal import Decimal

from fastapi import FastAPI, Query
from pydantic import BaseModel

INVENTORY_MS = int(os.getenv("STUB_INVENTORY_MS", "15"))
TAX_MS = int(os.getenv("STUB_TAX_MS", "25"))
SHIPPING_MS = int(os.getenv("STUB_SHIPPING_MS", "20"))

TAX_RATES = {"US": "0.0725", "CA": "0.13", "EU": "0.21", "UK": "0.20", "APAC": "0.10"}

app = FastAPI(title="Partner stubs")


def _stable(seed: str) -> int:
    return int(hashlib.sha1(seed.encode()).hexdigest()[:8], 16)


@app.get("/inventory/{sku}")
async def inventory(sku: str, quantity: int = Query(1)):
    await asyncio.sleep(INVENTORY_MS / 1000)
    on_hand = _stable(sku) % 500
    return {"sku": sku, "on_hand": on_hand, "available": on_hand >= quantity}


class InventoryBatch(BaseModel):
    items: list[dict]


@app.post("/inventory/batch")
async def inventory_batch(body: InventoryBatch):
    await asyncio.sleep(INVENTORY_MS / 1000)
    out = []
    for item in body.items:
        on_hand = _stable(item["sku"]) % 500
        out.append({"sku": item["sku"], "on_hand": on_hand, "available": on_hand >= item.get("quantity", 1)})
    return {"items": out}


class TaxRequest(BaseModel):
    region: str
    amount: str
    tax_classes: list[str] = []


@app.post("/tax/quote")
async def tax(body: TaxRequest):
    await asyncio.sleep(TAX_MS / 1000)
    rate = Decimal(TAX_RATES.get(body.region, "0.08"))
    if body.tax_classes and all(c == "exempt" for c in body.tax_classes):
        rate = Decimal("0")
    return {"region": body.region, "rate": str(rate), "tax": str((Decimal(body.amount) * rate).quantize(Decimal("0.01")))}


class ShippingRequest(BaseModel):
    region: str
    weight_kg: str


@app.post("/shipping/estimate")
async def shipping(body: ShippingRequest):
    await asyncio.sleep(SHIPPING_MS / 1000)
    weight = Decimal(body.weight_kg)
    base = Decimal("4.99") if body.region == "US" else Decimal("12.50")
    return {"cost": str((base + weight * Decimal("0.85")).quantize(Decimal("0.01"))), "days": 3 if body.region == "US" else 7}
