import random
from datetime import datetime
from decimal import Decimal

from app.pricing import MAX_STACK_CANDIDATES, Line, PromoRule, TierRule, _best_stack, _stack_promotions, price_line, price_order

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


def _enumerate_best_stack(candidates, headroom):
    candidates = sorted(candidates, reverse=True)[:MAX_STACK_CANDIDATES]
    best_value, best_ids = Decimal("0"), []
    for mask in range(1, 1 << len(candidates)):
        ids = [promo_id for bit, (_, promo_id) in enumerate(candidates) if mask >> bit & 1]
        value = sum((value for bit, (value, _) in enumerate(candidates) if mask >> bit & 1), Decimal("0"))
        if value <= headroom and (value > best_value or (value == best_value and len(ids) < len(best_ids))):
            best_value, best_ids = value, ids
    return best_value.quantize(Decimal("0.01")), best_ids


def test_best_stack_matches_full_enumeration():
    rng = random.Random(7)
    for _ in range(2000):
        candidates = [
            (Decimal(rng.choice([0, 1, 5, 50, 125, 250, 999, rng.randrange(1, 2000)])).scaleb(-2), promo_id)
            for promo_id in rng.sample(range(1, 500), rng.randrange(0, 11))
        ]
        headroom = Decimal(rng.randrange(-500, 5000)).scaleb(-3)
        assert _best_stack(candidates, headroom) == _enumerate_best_stack(candidates, headroom)


def _random_rules(rng):
    promos = tuple(
        promo(
            i,
            pct=str(rng.choice([0, 5, 10, 15])),
            amount=str(rng.choice([0, 1, 3])),
            stackable=rng.random() < 0.5,
            category_id=rng.choice([None, 1, 2, 3, 4]),
            code=rng.choice([None, None, "VIP"]),
            min_tier=rng.choice(["standard", "silver", "gold"]),
            min_quantity=rng.choice([1, 2, 5]),
        )
        for i in range(1, 41)
    )
    tiers = tuple(
        TierRule(rng.choice([1, 2, 3, 4]), rng.choice([1, 5, 10]), Decimal(rng.choice([1, 2, 4])))
        for _ in range(12)
    )
    return promos, tiers


def test_lines_priced_from_their_category_rules_match_all_rules():
    rng = random.Random(7)
    for _ in range(200):
        promos, tiers = _random_rules(rng)
        lines = [
            Line(f"SKU-{i}", rng.choice([1, 2, 3, 4, 5]), rng.choice([1, 2, 5, 12]), Decimal(rng.choice(["4.00", "19.99", "100.00"])))
            for i in range(rng.randint(1, 5))
        ]
        tier = rng.choice(["standard", "silver", "gold", "platinum"])
        codes = rng.choice([[], ["vip"]])
        expected = [price_line(line, tier, promos, tiers, {c.upper() for c in codes}, NOW) for line in lines]
        for rules in ((promos, tiers), (list(promos), list(tiers))):
            assert price_order(lines, tier, "US", *rules, codes, now=NOW).lines == expected


def test_new_rule_tuples_are_not_priced_from_a_stale_index():
    line = Line("SKU-1", 1, 1, Decimal("100.00"))
    first = (promo(1, pct="10", category_id=1),)
    assert price_order([line], "standard", "US", first, (), now=NOW).net_total == Decimal("90.00")
    assert price_order([line], "standard", "US", first, (), now=NOW).net_total == Decimal("90.00")
    second = (promo(2, pct="20", category_id=1),)
    assert price_order([line], "standard", "US", second, (), now=NOW).lines[0].applied_promotions == [2]
    promos = [promo(1, pct="10", category_id=1)]
    assert price_order([line], "standard", "US", promos, [], now=NOW).net_total == Decimal("90.00")
    promos[0] = promo(3, pct="30", category_id=1)
    assert price_order([line], "standard", "US", promos, [], now=NOW).lines[0].applied_promotions == [3]


def test_stacking_shortcut_matches_full_search():
    rng = random.Random(11)
    for _ in range(2000):
        stacked = [
            (Decimal(rng.choice([0, 1, 5, 50, 125, 999])).scaleb(-2), promo_id)
            for promo_id in range(1, rng.randint(0, 11) + 1)
        ]
        headroom = Decimal(rng.randint(-200, 4000)).scaleb(-2)
        assert _stack_promotions(stacked, headroom) == _best_stack(stacked, headroom)
