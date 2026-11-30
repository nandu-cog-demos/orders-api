from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import catalog
from app.db import Base
from app.models import Promotion, VolumeTier
from app.pricing import Line, price_order


@pytest.fixture
def rules_db(isolated_pricing_rules):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def cache_clock(monkeypatch):
    clock = [0]
    monkeypatch.setattr(catalog, "monotonic", lambda: clock[0])
    monkeypatch.setattr(catalog, "PRICING_RULES_TTL_S", 30)
    return clock


def test_pricing_rules_refresh_at_expiry(rules_db, cache_clock):
    first = catalog.pricing_rules(rules_db)
    assert first == ((), ())

    rules_db.add(VolumeTier(category_id=1, min_quantity=10, percent_off=Decimal("5")))
    rules_db.commit()

    cache_clock[0] = 29
    assert catalog.pricing_rules(rules_db) is first
    cache_clock[0] = 30
    assert catalog.pricing_rules(rules_db)[1][0].percent_off == Decimal("5")


def test_invalidation_refreshes_pricing_rules(rules_db, cache_clock):
    first = catalog.pricing_rules(rules_db)
    catalog.invalidate_pricing_rules()
    assert catalog.pricing_rules(rules_db) is not first


def test_cached_promotions_respect_time_windows(rules_db):
    now = datetime.utcnow()
    rules_db.add_all(
        [
            Promotion(
                starts_at=now + timedelta(minutes=1),
                ends_at=now + timedelta(minutes=2),
                percent_off=Decimal("10"),
            ),
            VolumeTier(category_id=1, min_quantity=10, percent_off=Decimal("5")),
        ]
    )
    rules_db.commit()
    rules = catalog.pricing_rules(rules_db)
    lines = [Line("SKU", 1, 10, Decimal("10"))]

    before = price_order(lines, "standard", "US", *rules, now=now)
    during = price_order(lines, "standard", "US", *rules, now=now + timedelta(minutes=1))
    after = price_order(lines, "standard", "US", *rules, now=now + timedelta(minutes=3))

    assert before.net_total == after.net_total == Decimal("95.00")
    assert during.net_total == Decimal("85.00")
    assert during.lines[0].applied_promotions == [1]
