"""Order pricing engine.

Pure functions over plain dataclasses so callers (API, batch jobs) share one
implementation. `price_order` is called on every order read and every quote.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_EVEN, Decimal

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


def _volume_pct(line: Line, tiers: Sequence[TierRule]) -> Decimal:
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
    without pushing the line below the margin floor.

    Candidate values are whole cents (see `_promo_value`), so subsets are summed as
    integer cents, each from a smaller subset's sum, in the same mask order as a
    plain enumeration: same winner, same tie-break (fewest promotions, then first found).
    """
    candidates = sorted(candidates, reverse=True)[:MAX_STACK_CANDIDATES]
    cents = [int(value.scaleb(2)) for value, _ in candidates]
    limit = math.floor(headroom.scaleb(2))
    sums = [0] * (1 << len(cents))
    best_value, best_mask, best_count = 0, 0, 0
    for mask in range(1, len(sums)):
        low = mask & -mask
        value = sums[mask ^ low] + cents[low.bit_length() - 1]
        sums[mask] = value
        if value <= limit and (value > best_value or (value == best_value and mask.bit_count() < best_count)):
            best_value, best_mask, best_count = value, mask, mask.bit_count()
    best_ids = [promo_id for bit, (_, promo_id) in enumerate(candidates) if best_mask >> bit & 1]
    return _round(Decimal(best_value).scaleb(-2)), best_ids


def _stack_promotions(stacked: list[tuple[Decimal, int]], headroom: Decimal) -> tuple[Decimal, list[int]]:
    candidates = sorted(stacked, reverse=True)[:MAX_STACK_CANDIDATES]
    total = sum((value for value, _ in candidates), Decimal("0"))
    if total <= headroom and all(value > 0 for value, _ in candidates):
        # Every value is positive, so the whole stack beats each smaller subset.
        return _round(total), [promo_id for _, promo_id in candidates]
    return _best_stack(candidates, headroom)


class _RulesByCategory:
    """The promotions and volume tiers that can apply to each category, in their
    original order, so a line only scans its own category's rules plus the
    category-wide promotions."""

    def __init__(self, promotions: Sequence[PromoRule], tiers: Sequence[TierRule]):
        self._promotions = promotions
        self._tiers = tiers
        self._by_category: dict[int, tuple[tuple[PromoRule, ...], tuple[TierRule, ...]]] = {}

    def get(self, category_id: int) -> tuple[tuple[PromoRule, ...], tuple[TierRule, ...]]:
        rules = self._by_category.get(category_id)
        if rules is None:
            rules = (
                tuple(p for p in self._promotions if p.category_id is None or p.category_id == category_id),
                tuple(t for t in self._tiers if t.category_id == category_id),
            )
            self._by_category[category_id] = rules
        return rules


# Rules from the catalog cache are the same tuples until it refreshes, so their
# index is kept across orders. Lists can change in place and get a fresh index.
_shared_index: tuple[tuple[PromoRule, ...], tuple[TierRule, ...], _RulesByCategory] | None = None


def _rules_by_category(promotions: Sequence[PromoRule], tiers: Sequence[TierRule]) -> _RulesByCategory:
    global _shared_index
    shared = _shared_index
    if shared is not None and shared[0] is promotions and shared[1] is tiers:
        return shared[2]
    index = _RulesByCategory(promotions, tiers)
    if isinstance(promotions, tuple) and isinstance(tiers, tuple):
        _shared_index = (promotions, tiers, index)
    return index


def price_line(
    line: Line,
    tier: str,
    promotions: Sequence[PromoRule],
    tiers: Sequence[TierRule],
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

    combo_value, combo_ids = _stack_promotions(stacked, running - floor)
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
    promotions: Sequence[PromoRule],
    tiers: Sequence[TierRule],
    codes: list[str] | None = None,
    now: datetime | None = None,
) -> PricedOrder:
    now = now or datetime.utcnow()
    code_set = {c.upper() for c in (codes or [])}
    rules = _rules_by_category(promotions, tiers)
    priced = [price_line(line, tier, *rules.get(line.category_id), code_set, now) for line in lines]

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
