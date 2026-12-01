from decimal import Decimal

from fastapi import FastAPI, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from app import catalog, partners
from app.db import SessionLocal
from app.models import Customer, Order, OrderItem, Product
from app.pricing import Line, price_order
from app.schemas import (
    LineOut,
    OrderOut,
    OrderSummaryOut,
    QuoteOut,
    QuoteRequest,
    TotalsOut,
)

app = FastAPI(title="Orders API", version="1.4.0")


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


@app.get("/orders/{order_id}", response_model=OrderOut)
def get_order(order_id: int):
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
        promotions = catalog.active_promotions(session)
        tiers = catalog.volume_tiers(session)

        lines = [
            Line(item.product.sku, item.product.category_id, item.quantity, item.unit_price)
            for item in order.items
        ]
        priced = price_order(lines, customer.tier, order.shipping_region, promotions, tiers)

        out_lines = []
        for item, priced_line in zip(order.items, priced.lines):
            stock = partners.check_inventory(item.product.sku, item.quantity)
            out_lines.append(
                LineOut(
                    sku=item.product.sku,
                    name=item.product.name,
                    category=item.product.category.name,
                    quantity=item.quantity,
                    list_total=priced_line.list_total,
                    discount=priced_line.discount,
                    net_total=priced_line.net_total,
                    in_stock=stock["available"],
                    applied_promotions=priced_line.applied_promotions,
                )
            )

        tax = partners.quote_tax(
            order.shipping_region,
            priced.net_total,
            [item.product.category.tax_class for item in order.items],
        )
        return OrderOut(
            id=order.id,
            customer_id=order.customer_id,
            status=order.status,
            created_at=order.created_at.isoformat(),
            lines=out_lines,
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


@app.post("/quotes", response_model=QuoteOut)
def create_quote(req: QuoteRequest):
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

        promotions = catalog.active_promotions(session)
        tiers = catalog.volume_tiers(session)
        lines = [
            Line(p.sku, p.category_id, item.quantity, p.base_price)
            for p, item in zip(products, req.items)
        ]
        priced = price_order(lines, customer.tier, region, promotions, tiers, req.promo_codes)

        out_lines = []
        for product, item, priced_line in zip(products, req.items, priced.lines):
            stock = partners.check_inventory(product.sku, item.quantity)
            out_lines.append(
                LineOut(
                    sku=product.sku,
                    name=product.name,
                    category=product.category.name,
                    quantity=item.quantity,
                    list_total=priced_line.list_total,
                    discount=priced_line.discount,
                    net_total=priced_line.net_total,
                    in_stock=stock["available"],
                    applied_promotions=priced_line.applied_promotions,
                )
            )

        tax = partners.quote_tax(region, priced.net_total, [p.category.tax_class for p in products])
        weight = sum((p.weight_kg * item.quantity for p, item in zip(products, req.items)), Decimal("0"))
        shipping = partners.estimate_shipping(region, weight)
        return QuoteOut(
            customer_id=customer.id,
            lines=out_lines,
            totals=_totals(priced, Decimal(tax["tax"]), Decimal(shipping["cost"])),
            estimated_delivery_days=shipping["days"],
        )
