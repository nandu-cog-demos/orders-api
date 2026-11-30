from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from random import Random

import pytest

from app import pricing
from app.pricing import Line, PromoRule, TierRule, price_order

NOW = datetime(2026, 11, 20)


def promo(id, pct="0", amount="0", stackable=False, category_id=None, code=None, min_tier="standard", min_quantity=1):
    return PromoRule(
        id=id,
        code=code,
        category_id=category_id,
        min_quantity=min_quantity,
        min_tier=min_tier,
        percent_off=Decimal(pct),
        amount_off=Decimal(amount),
        stackable=stackable,
        starts_at=datetime(2026, 1, 1),
        ends_at=datetime(2027, 1, 1),
    )


def test_no_promotions_is_list_price():
    priced = price_order([Line("SKU-1", 1, 2, Decimal("10.00"))], "standard", "US", [], [], now=NOW)
    assert priced.subtotal == Decimal("20.00")
    assert priced.net_total == Decimal("20.00")
    assert priced.discount_total == Decimal("0.00")


def test_best_exclusive_promotion_wins():
    promos = [promo(1, pct="5"), promo(2, pct="10"), promo(3, amount="0.50")]
    priced = price_order([Line("SKU-1", 1, 1, Decimal("100.00"))], "standard", "US", promos, [], now=NOW)
    assert priced.lines[0].applied_promotions == [2]
    assert priced.net_total == Decimal("90.00")


def test_volume_tier_and_loyalty_combine():
    tiers = [TierRule(1, 10, Decimal("2")), TierRule(1, 25, Decimal("4"))]
    priced = price_order([Line("SKU-1", 1, 25, Decimal("4.00"))], "gold", "US", [], tiers, now=NOW)
    # 4% volume + 4% gold loyalty
    assert priced.net_total == Decimal("92.00")


def test_codes_and_tiers_gate_promotions():
    promos = [promo(1, pct="20", code="VIP"), promo(2, pct="15", min_tier="platinum")]
    line = Line("SKU-1", 1, 1, Decimal("50.00"))
    assert price_order([line], "standard", "US", promos, [], now=NOW).net_total == Decimal("50.00")
    assert price_order([line], "standard", "US", promos, [], codes=["vip"], now=NOW).net_total == Decimal("40.00")
    assert price_order([line], "platinum", "US", promos, [], now=NOW).lines[0].applied_promotions == [2]


def test_stacking_never_crosses_margin_floor():
    promos = [promo(i, pct="10", stackable=True) for i in range(1, 9)]
    priced = price_order([Line("SKU-1", 1, 1, Decimal("100.00"))], "standard", "US", promos, [], now=NOW)
    assert priced.net_total >= Decimal("55.00")
    assert len(priced.lines[0].applied_promotions) == 4


def test_region_fx_applies_to_totals():
    priced = price_order([Line("SKU-1", 1, 1, Decimal("10.00"))], "standard", "CA", [], [], now=NOW)
    assert priced.currency == "CA"
    assert priced.subtotal == Decimal("13.60")


@pytest.fixture
def native_stack(monkeypatch):
    native = pytest.importorskip("orders_pricing_native")
    calls = []

    def select_stack(values, headroom):
        calls.append((values, headroom))
        return native.select_stack(values, headroom)

    with monkeypatch.context() as patch:
        patch.setattr(pricing, "_select_stack", select_stack)
        yield calls


def test_native_pricing_parity(native_stack, monkeypatch):
    rng = Random(72)
    for case in range(250):
        lines = [
            Line(f"SKU-{i}", rng.randrange(1, 4), rng.randrange(1, 26), Decimal(rng.randrange(1, 50000)).scaleb(-3))
            for i in range(1, rng.randrange(2, 7))
        ]
        promotions = [
            replace(
                promo(
                    i, pct=str(Decimal(rng.randrange(5001)).scaleb(-2)),
                    amount=str(Decimal(rng.randrange(100)).scaleb(-3)),
                    stackable=rng.random() < 0.8,
                    category_id=rng.choice([None, None, 1, 2, 3]),
                    code=rng.choice([None, None, "VIP", "OTHER"]),
                    min_tier=rng.choice(list(pricing.TIER_RANK)),
                    min_quantity=rng.randrange(1, 5),
                ),
                ends_at=NOW + timedelta(days=rng.choice([-1, 0, 1, 100])),
            )
            for i in range(case % 30)
        ]
        tiers = [TierRule(category, 5, Decimal("2.50")) for category in range(1, 4)]
        args = (
            lines, rng.choice(list(pricing.TIER_RANK)), rng.choice([*pricing.REGION_FX, "NZ"]),
            promotions, tiers, rng.choice([None, ["vip"], ["Vip", "Other"]]), NOW,
        )
        with monkeypatch.context() as patch:
            patch.setattr(pricing, "_select_stack", None)
            expected = price_order(*args)
        assert repr(price_order(*args)) == repr(expected)
    assert len(native_stack) >= 100


@pytest.mark.parametrize(
    ("amounts", "expected"),
    [
        (["5.005"] * 10, [10, 9, 8, 7, 6, 5, 4, 3]),
        (["25", "20", "45"], [3]),
        (["0.005", "0.015"], [2]),
    ],
)
def test_native_stack_tie_breaking_and_half_even(native_stack, amounts, expected):
    promos = [promo(i, amount=amount, stackable=True) for i, amount in enumerate(amounts, 1)]
    priced = price_order([Line("SKU-1", 1, 1, Decimal("100.00"))], "standard", "US", promos, [], now=NOW)
    assert priced.lines[0].applied_promotions == expected
    assert len(native_stack) == 1


@pytest.mark.parametrize(("precision", "unit_price"), [(10, "100.00"), (28, "10000000000000.00")])
def test_native_falls_back_for_decimal_limits(native_stack, precision, unit_price):
    promos = [promo(1, pct="5", stackable=True), promo(2, pct="10", stackable=True)]
    with localcontext(prec=precision):
        priced = price_order([Line("SKU-1", 1, 1, Decimal(unit_price))], "standard", "US", promos, [], now=NOW)
    assert priced.lines[0].applied_promotions == [2, 1]
    assert not native_stack
