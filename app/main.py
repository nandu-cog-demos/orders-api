import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import bindparam, func, select

from app import catalog, partners
from app.db import SessionLocal
from app.models import Category, Customer, Order, OrderItem, Product
from app.pricing import Line, PricedLine, price_order
from app.schemas import (
    LineOut,
    OrderOut,
    OrderSummaryOut,
    QuoteOut,
    QuoteRequest,
    TotalsOut,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with partners.create_client() as client:
        yield {
            "partner_client": partners.PartnerClient(client),
            "partner_request_slots": asyncio.Semaphore(12),
            "order_preparation_slots": asyncio.Semaphore(8),
        }


app = FastAPI(title="Orders API", version="1.4.0", lifespan=lifespan)


async def _admit_partner_request(request: Request):
    async with request.state.partner_request_slots:
        yield


@dataclass
class _LineDetails:
    name: str
    category: str
    tax_class: str


@dataclass
class _OrderHeader:
    id: int
    customer_id: int
    status: str
    created_at: object
    shipping_region: str


# Reads select plain columns in one statement each: no ORM instances, identity map or
# follow-up relationship loads. Statements are built once so their cache keys are reused.
_ORDER_ROWS = (
    select(
        Order.id, Order.customer_id, Order.status, Order.created_at, Order.shipping_region, Customer.tier,
        OrderItem.quantity, OrderItem.unit_price,
        Product.sku, Product.category_id, Product.name, Category.name, Category.tax_class,
    )
    .join(Customer, Customer.id == Order.customer_id)
    .outerjoin(OrderItem, OrderItem.order_id == Order.id)
    .outerjoin(Product, Product.id == OrderItem.product_id)
    .outerjoin(Category, Category.id == Product.category_id)
    .where(Order.id == bindparam("order_id"))
    .order_by(OrderItem.id)
)

_RECENT_ORDERS = (
    select(Order.id, Order.status, Order.created_at)
    .where(Order.customer_id == bindparam("customer_id"))
    .order_by(Order.created_at.desc())
    .limit(bindparam("limit"))
    .subquery()
)
_ORDER_HISTORY = (
    select(
        _RECENT_ORDERS.c.id,
        _RECENT_ORDERS.c.status,
        _RECENT_ORDERS.c.created_at,
        func.coalesce(func.sum(OrderItem.quantity), 0),
        func.coalesce(func.sum(OrderItem.unit_price * OrderItem.quantity), 0),
    )
    .outerjoin(OrderItem, OrderItem.order_id == _RECENT_ORDERS.c.id)
    .group_by(_RECENT_ORDERS.c.id, _RECENT_ORDERS.c.status, _RECENT_ORDERS.c.created_at)
    .order_by(_RECENT_ORDERS.c.created_at.desc())
)
_CUSTOMER_EXISTS = select(Customer.id).where(Customer.id == bindparam("customer_id"))

_QUOTE_CUSTOMER = select(Customer.id, Customer.tier, Customer.region).where(Customer.id == bindparam("customer_id"))
_QUOTE_PRODUCTS = (
    select(
        Product.sku, Product.category_id, Product.base_price, Product.weight_kg,
        Product.name, Category.name, Category.tax_class,
    )
    .join(Category, Category.id == Product.category_id)
    .where(Product.sku.in_(bindparam("skus", expanding=True)))
)


def _line_outputs(lines: list[PricedLine], details: list[_LineDetails], stock: list[bool]) -> list[LineOut]:
    return [
        LineOut(
            sku=line.sku,
            name=detail.name,
            category=detail.category,
            quantity=line.quantity,
            list_total=line.list_total,
            discount=line.discount,
            net_total=line.net_total,
            in_stock=available,
            applied_promotions=line.applied_promotions,
        )
        for line, detail, available in zip(lines, details, stock, strict=True)
    ]


@app.get("/healthz")
def healthz():
    return {"ok": True}


def _totals(priced, tax: Decimal, shipping: Decimal) -> TotalsOut:
    return TotalsOut(
        subtotal=priced.subtotal,
        discount_total=priced.discount_total,
        net_total=priced.net_total,
        tax=tax,
        shipping=shipping,
        grand_total=priced.net_total + tax + shipping,
        currency=priced.currency,
    )


def _prepare_order(order_id: int):
    with SessionLocal() as session:
        rows = session.execute(_ORDER_ROWS, {"order_id": order_id}).all()
        if not rows:
            raise HTTPException(404, "order not found")
        first = rows[0]
        order = _OrderHeader(first[0], first[1], first[2], first[3], first[4])
        items = [row for row in rows if row[8] is not None]
        promotions = catalog.active_promotions(session)
        tiers = catalog.volume_tiers(session)

        lines = [Line(row[8], row[9], row[6], row[7]) for row in items]
        priced = price_order(lines, first[5], order.shipping_region, promotions, tiers)
        details = [_LineDetails(row[10], row[11], row[12]) for row in items]
        return order, priced, details


@app.get("/orders/{order_id}", response_model=OrderOut, dependencies=[Depends(_admit_partner_request)])
async def get_order(order_id: int, request: Request):
    async with request.state.order_preparation_slots:
        order, priced, details = await run_in_threadpool(_prepare_order, order_id)
    client = request.state.partner_client
    stock, tax = await asyncio.gather(
        partners.check_inventory_batch(client, [(line.sku, line.quantity) for line in priced.lines]),
        partners.quote_tax(
            client,
            order.shipping_region,
            priced.net_total,
            [detail.tax_class for detail in details],
        ),
    )
    return OrderOut(
        id=order.id,
        customer_id=order.customer_id,
        status=order.status,
        created_at=order.created_at.isoformat(),
        lines=_line_outputs(priced.lines, details, stock),
        totals=_totals(priced, Decimal(tax["tax"]), Decimal("0")),
    )


@app.get("/customers/{customer_id}/orders", response_model=list[OrderSummaryOut])
def list_customer_orders(customer_id: int, limit: int = 10):
    with SessionLocal() as session:
        rows = session.execute(_ORDER_HISTORY, {"customer_id": customer_id, "limit": max(0, min(limit, 50))}).all()
        if not rows and session.execute(_CUSTOMER_EXISTS, {"customer_id": customer_id}).first() is None:
            raise HTTPException(404, "customer not found")
        return [
            OrderSummaryOut(
                id=order_id,
                status=status,
                created_at=created_at.isoformat(),
                item_count=item_count,
                subtotal=subtotal,
            )
            for order_id, status, created_at, item_count, subtotal in rows
        ]


def _prepare_quote(req: QuoteRequest):
    with SessionLocal() as session:
        customer = session.execute(_QUOTE_CUSTOMER, {"customer_id": req.customer_id}).first()
        if customer is None:
            raise HTTPException(404, "customer not found")
        customer_id, tier, customer_region = customer
        region = req.shipping_region or customer_region

        by_sku = {
            row[0]: row
            for row in session.execute(_QUOTE_PRODUCTS, {"skus": list({item.sku for item in req.items})})
        }
        products = []
        for item in req.items:
            product = by_sku.get(item.sku)
            if product is None:
                raise HTTPException(422, f"unknown sku {item.sku}")
            products.append(product)

        promotions = catalog.active_promotions(session)
        tiers = catalog.volume_tiers(session)
        lines = [Line(p[0], p[1], item.quantity, p[2]) for p, item in zip(products, req.items)]
        priced = price_order(lines, tier, region, promotions, tiers, req.promo_codes)
        details = [_LineDetails(p[4], p[5], p[6]) for p in products]
        weight = sum((p[3] * item.quantity for p, item in zip(products, req.items)), Decimal("0"))
        return customer_id, region, priced, details, weight


@app.post("/quotes", response_model=QuoteOut, dependencies=[Depends(_admit_partner_request)])
async def create_quote(req: QuoteRequest, request: Request):
    async with request.state.order_preparation_slots:
        customer_id, region, priced, details, weight = await run_in_threadpool(_prepare_quote, req)
    client = request.state.partner_client
    stock, tax, shipping = await asyncio.gather(
        partners.check_inventory_batch(client, [(line.sku, line.quantity) for line in priced.lines]),
        partners.quote_tax(client, region, priced.net_total, [detail.tax_class for detail in details]),
        partners.estimate_shipping(client, region, weight),
    )
    return QuoteOut(
        customer_id=customer_id,
        lines=_line_outputs(priced.lines, details, stock),
        totals=_totals(priced, Decimal(tax["tax"]), Decimal(shipping["cost"])),
        estimated_delivery_days=shipping["days"],
    )
