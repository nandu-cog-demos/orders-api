from decimal import Decimal

from pydantic import BaseModel, Field


class QuoteItem(BaseModel):
    sku: str
    quantity: int = Field(gt=0, le=1000)


class QuoteRequest(BaseModel):
    customer_id: int
    items: list[QuoteItem] = Field(min_length=1, max_length=50)
    promo_codes: list[str] = []
    shipping_region: str | None = None


class LineOut(BaseModel):
    sku: str
    name: str
    category: str
    quantity: int
    list_total: Decimal
    discount: Decimal
    net_total: Decimal
    in_stock: bool
    applied_promotions: list[int]


class TotalsOut(BaseModel):
    subtotal: Decimal
    discount_total: Decimal
    net_total: Decimal
    tax: Decimal
    shipping: Decimal
    grand_total: Decimal
    currency: str


class OrderOut(BaseModel):
    id: int
    customer_id: int
    status: str
    created_at: str
    lines: list[LineOut]
    totals: TotalsOut


class OrderSummaryOut(BaseModel):
    id: int
    status: str
    created_at: str
    item_count: int
    subtotal: Decimal


class QuoteOut(BaseModel):
    customer_id: int
    lines: list[LineOut]
    totals: TotalsOut
    estimated_delivery_days: int
