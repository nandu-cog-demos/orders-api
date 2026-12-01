import os
from math import isfinite


def _pricing_rules_ttl_s() -> float:
    default = 30.0
    try:
        ttl = float(os.getenv("PRICING_RULES_TTL_S", str(default)))
    except ValueError:
        return default
    return ttl if isfinite(ttl) and ttl >= 0 else default


DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://orders:orders@localhost:5432/orders")
PARTNER_BASE_URL = os.getenv("PARTNER_BASE_URL", "http://localhost:9000")
PARTNER_TIMEOUT_S = float(os.getenv("PARTNER_TIMEOUT_S", "2.0"))
PRICING_RULES_TTL_S = _pricing_rules_ttl_s()
