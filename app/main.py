import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from app import catalog, partners
from app.db import SessionLocal
from app.models import Customer, Order, OrderItem, Product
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


def _line_details(product: Product) -> _LineDetails:
    return _LineDetails(product.name, product.category.name, product.category.tax_class)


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
        order = session.scalars(
            select(Order)
            .where(Order.id == order_id)
            .options(
                joinedload(Order.customer),
                selectinload(Order.items).joinedload(OrderItem.product).joinedload(Product.category),
            )
        ).first()
        if order is None:
            raise HTTPException(404, "order not found")

        customer = order.customer
        promotions, tiers = catalog.pricing_rules(session)

        lines = [
            Line(item.product.sku, item.product.category_id, item.quantity, item.unit_price)
            for item in order.items
        ]
        priced = price_order(lines, customer.tier, order.shipping_region, promotions, tiers)
        details = [_line_details(item.product) for item in order.items]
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
        customer = session.get(Customer, customer_id)
        if customer is None:
            raise HTTPException(404, "customer not found")

        orders = session.scalars(
            select(Order)
            .where(Order.customer_id == customer_id)
            .order_by(Order.created_at.desc())
            .limit(min(limit, 50))
            .options(selectinload(Order.items))
        ).all()

        summaries = []
        for order in orders:
            subtotal = sum((i.unit_price * i.quantity for i in order.items), Decimal("0"))
            summaries.append(
                OrderSummaryOut(
                    id=order.id,
                    status=order.status,
                    created_at=order.created_at.isoformat(),
                    item_count=sum(i.quantity for i in order.items),
                    subtotal=subtotal,
                )
            )
        return summaries


def _prepare_quote(req: QuoteRequest):
    with SessionLocal() as session:
        customer = session.get(Customer, req.customer_id)
        if customer is None:
            raise HTTPException(404, "customer not found")
        region = req.shipping_region or customer.region

        by_sku = {
            p.sku: p
            for p in session.scalars(
                select(Product)
                .where(Product.sku.in_({item.sku for item in req.items}))
                .options(joinedload(Product.category))
            )
        }
        products = []
        for item in req.items:
            product = by_sku.get(item.sku)
            if product is None:
                raise HTTPException(422, f"unknown sku {item.sku}")
            products.append(product)

        promotions, tiers = catalog.pricing_rules(session)
        lines = [
            Line(p.sku, p.category_id, item.quantity, p.base_price)
            for p, item in zip(products, req.items)
        ]
        priced = price_order(lines, customer.tier, region, promotions, tiers, req.promo_codes)
        details = [_line_details(product) for product in products]
        weight = sum((p.weight_kg * item.quantity for p, item in zip(products, req.items)), Decimal("0"))
        return customer.id, region, priced, details, weight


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
