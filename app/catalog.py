"""Loads pricing inputs (promotions, volume tiers) from the database."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Promotion, VolumeTier
from app.pricing import PromoRule, TierRule


def active_promotions(session: Session) -> list[PromoRule]:
    now = datetime.utcnow()
    rows = session.scalars(
        select(Promotion).where(Promotion.active.is_(True), Promotion.ends_at >= now)
    ).all()
    return [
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
    ]


def volume_tiers(session: Session) -> list[TierRule]:
    rows = session.scalars(select(VolumeTier)).all()
    return [TierRule(t.category_id, t.min_quantity, t.percent_off) for t in rows]
