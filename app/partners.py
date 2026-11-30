"""Clients for partner services: inventory, tax and shipping."""

from decimal import Decimal

import requests

from app.config import PARTNER_BASE_URL, PARTNER_TIMEOUT_S


def check_inventory(sku: str, quantity: int) -> dict:
    resp = requests.get(
        f"{PARTNER_BASE_URL}/inventory/{sku}",
        params={"quantity": quantity},
        timeout=PARTNER_TIMEOUT_S,
    )
    resp.raise_for_status()
    return resp.json()


def quote_tax(region: str, amount: Decimal, tax_classes: list[str]) -> dict:
    resp = requests.post(
        f"{PARTNER_BASE_URL}/tax/quote",
        json={"region": region, "amount": str(amount), "tax_classes": tax_classes},
        timeout=PARTNER_TIMEOUT_S,
    )
    resp.raise_for_status()
    return resp.json()


def estimate_shipping(region: str, weight_kg: Decimal) -> dict:
    resp = requests.post(
        f"{PARTNER_BASE_URL}/shipping/estimate",
        json={"region": region, "weight_kg": str(weight_kg)},
        timeout=PARTNER_TIMEOUT_S,
    )
    resp.raise_for_status()
    return resp.json()
