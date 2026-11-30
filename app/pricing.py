"""Order pricing engine.

Pure functions over plain dataclasses. `price_order` is called on every
order read and every quote.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal, getcontext
from os import getenv

CENT = Decimal("0.01")
TIER_RANK = {"standard": 0, "silver": 1, "gold": 2, "platinum": 3}
LOYALTY_PCT = {
    "standard": Decimal("0"),
    "silver": Decimal("2"),
    "gold": Decimal("4"),
    "platinum": Decimal("6"),
}
REGION_FX = {
    "US": Decimal("1"),
    "CA": Decimal("1.36"),
    "EU": Decimal("0.92"),
    "UK": Decimal("0.79"),
    "APAC": Decimal("1.52"),
}
# Never discount below this fraction of list price.
MARGIN_FLOOR = Decimal("0.55")
MAX_STACK_CANDIDATES = 8
NATIVE_STACK_LIMIT = Decimal("1e12")

_select_stack = None
if getenv("ORDERS_RUST_PRICING") == "1":
    try:
        from orders_pricing_native import select_stack as _select_stack
    except ModuleNotFoundError as exc:
        if exc.name != "orders_pricing_native":
            raise


@dataclass(frozen=True)
class Line:
    sku: str
    category_id: int
    quantity: int
    unit_price: Decimal


@dataclass(frozen=True)
class PromoRule:
    id: int
    code: str | None
    category_id: int | None
    min_quantity: int
    min_tier: str
    percent_off: Decimal
    amount_off: Decimal
    stackable: bool
    starts_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class TierRule:
    category_id: int
    min_quantity: int
    percent_off: Decimal


@dataclass
class PricedLine:
    sku: str
    quantity: int
    list_total: Decimal
    discount: Decimal
    net_total: Decimal
    applied_promotions: list[int] = field(default_factory=list)


@dataclass
class PricedOrder:
    lines: list[PricedLine]
    subtotal: Decimal
    discount_total: Decimal
    net_total: Decimal
    currency: str
    fx_rate: Decimal


def _round(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)


def _volume_pct(line: Line, tiers: list[TierRule]) -> Decimal:
    best = Decimal("0")
    for tier in tiers:
        if tier.category_id == line.category_id and line.quantity >= tier.min_quantity:
            if tier.percent_off > best:
                best = tier.percent_off
    return best


def _promo_applies(promo: PromoRule, line: Line, tier: str, codes: set[str], now: datetime) -> bool:
    if not (promo.starts_at <= now <= promo.ends_at):
        return False
    if promo.code is not None and promo.code not in codes:
        return False
    if promo.category_id is not None and promo.category_id != line.category_id:
        return False
    if line.quantity < promo.min_quantity:
        return False
    return TIER_RANK[tier] >= TIER_RANK[promo.min_tier]


def _promo_value(promo: PromoRule, unit: Decimal, quantity: int) -> Decimal:
    pct = unit * quantity * promo.percent_off / Decimal(100)
    amt = promo.amount_off * quantity
    return _round(max(pct, amt))


def _best_stack(candidates: list[tuple[Decimal, int]], headroom: Decimal) -> tuple[Decimal, list[int]]:
    """Pick the subset of stackable promotions that saves the customer the most
    without pushing the line below the margin floor."""
    candidates = sorted(candidates, reverse=True)[:MAX_STACK_CANDIDATES]
    if _select_stack is not None and len(candidates) >= 2:
        context = getcontext()
        # price_line supplies cent-quantized amounts. Keep Decimal arithmetic
        # when conversion or an eight-term sum might change context flags.
        if (
            context.prec >= 16 and context.Emax >= 16 and context.Emin <= -2 and not context.clamp
            and -NATIVE_STACK_LIMIT < headroom < NATIVE_STACK_LIMIT
            and -NATIVE_STACK_LIMIT < candidates[-1][0] <= candidates[0][0] < NATIVE_STACK_LIMIT
        ):
            cents, mask = _select_stack([int(value * 100) for value, _ in candidates], int(headroom * 100))
            return Decimal(cents).scaleb(-2), [
                promo_id for bit, (_, promo_id) in enumerate(candidates) if mask >> bit & 1
            ]

    best_value, best_ids = Decimal("0"), []
    for mask in range(1, 1 << len(candidates)):
        value = Decimal("0")
        ids = []
        for bit, (promo_value, promo_id) in enumerate(candidates):
            if mask >> bit & 1:
                value += promo_value
                ids.append(promo_id)
        if value <= headroom and (value > best_value or (value == best_value and len(ids) < len(best_ids))):
            best_value, best_ids = value, ids
    return _round(best_value), best_ids


def price_line(
    line: Line,
    tier: str,
    promotions: list[PromoRule],
    tiers: list[TierRule],
    codes: set[str],
    now: datetime,
) -> PricedLine:
    list_total = _round(line.unit_price * line.quantity)
    floor = _round(list_total * MARGIN_FLOOR)

    pct = _volume_pct(line, tiers) + LOYALTY_PCT[tier]
    running = _round(list_total * (Decimal(100) - pct) / Decimal(100))

    best_exclusive: tuple[Decimal, int] | None = None
    stacked: list[tuple[Decimal, int]] = []
    for promo in promotions:
        if not _promo_applies(promo, line, tier, codes, now):
            continue
        value = _promo_value(promo, line.unit_price, line.quantity)
        if promo.stackable:
            stacked.append((value, promo.id))
        elif best_exclusive is None or value > best_exclusive[0]:
            best_exclusive = (value, promo.id)

    applied: list[int] = []
    if best_exclusive is not None:
        running -= best_exclusive[0]
        applied.append(best_exclusive[1])

    combo_value, combo_ids = _best_stack(stacked, running - floor)
    running -= combo_value
    applied.extend(combo_ids)

    net = max(_round(running), floor)
    return PricedLine(
        sku=line.sku,
        quantity=line.quantity,
        list_total=list_total,
        discount=list_total - net,
        net_total=net,
        applied_promotions=applied,
    )


def price_order(
    lines: list[Line],
    tier: str,
    region: str,
    promotions: list[PromoRule],
    tiers: list[TierRule],
    codes: list[str] | None = None,
    now: datetime | None = None,
) -> PricedOrder:
    now = now or datetime.utcnow()
    code_set = {c.upper() for c in (codes or [])}
    priced = [price_line(line, tier, promotions, tiers, code_set, now) for line in lines]

    fx = REGION_FX.get(region, Decimal("1"))
    subtotal = _round(sum((p.list_total for p in priced), Decimal("0")) * fx)
    net = _round(sum((p.net_total for p in priced), Decimal("0")) * fx)
    return PricedOrder(
        lines=priced,
        subtotal=subtotal,
        discount_total=subtotal - net,
        net_total=net,
        currency="USD" if region == "US" else region,
        fx_rate=fx,
    )
