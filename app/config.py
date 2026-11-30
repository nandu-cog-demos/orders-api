import os

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://orders:orders@localhost:5432/orders")
PARTNER_BASE_URL = os.getenv("PARTNER_BASE_URL", "http://localhost:9000")
PARTNER_TIMEOUT_S = float(os.getenv("PARTNER_TIMEOUT_S", "2.0"))
PRICING_RULES_TTL_S = float(os.getenv("PRICING_RULES_TTL_S", "30"))
