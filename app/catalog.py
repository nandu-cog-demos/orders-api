"""Loads pricing inputs (promotions, volume tiers) from the database."""

from datetime import datetime
from threading import Lock
from time import monotonic

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import PRICING_RULES_TTL_S
from app.models import Promotion, VolumeTier
from app.pricing import PromoRule, TierRule

PricingRules = tuple[tuple[PromoRule, ...], tuple[TierRule, ...]]

_lock = Lock()
_cached_rules: PricingRules | None = None
_expires_at = 0.0


def pricing_rules(session: Session) -> PricingRules:
    global _cached_rules, _expires_at
    with _lock:
        if _cached_rules is None or monotonic() >= _expires_at:
            _cached_rules = _load_rules(session)
            _expires_at = monotonic() + PRICING_RULES_TTL_S
        return _cached_rules


def invalidate_pricing_rules() -> None:
    global _cached_rules
    with _lock:
        _cached_rules = None


def _load_rules(session: Session) -> PricingRules:
    now = datetime.utcnow()
    rows = session.scalars(
        select(Promotion).where(Promotion.active.is_(True), Promotion.ends_at >= now)
    ).all()
    promotions = tuple(
        PromoRule(
            id=p.id,
            code=p.code,
            category_id=p.category_id,
            min_quantity=p.min_quantity,
            min_tier=p.min_tier,
            percent_off=p.percent_off,
            amount_off=p.amount_off,
            stackable=p.stackable,
            starts_at=p.starts_at,
            ends_at=p.ends_at,
        )
        for p in rows
    )
    rows = session.scalars(select(VolumeTier)).all()
    tiers = tuple(TierRule(t.category_id, t.min_quantity, t.percent_off) for t in rows)
    return promotions, tiers
