# Orders API

Order reads, order history and price quotes for the storefront and B2B portal.
FastAPI + SQLAlchemy on Postgres; inventory, tax and shipping come from partner services.

| Endpoint | What it does | Share of traffic |
|---|---|---|
| `GET /orders/{id}` | Order with re-priced lines, live stock and tax | 50% |
| `GET /customers/{id}/orders` | Latest orders for a customer | 20% |
| `POST /quotes` | Price a basket: promotions, volume tiers, tax, shipping | 30% |

## Performance goal

**p95 under 100 ms at 500 requests per second on the k6 benchmark, and keep it there.**
See [docs/PERFORMANCE.md](docs/PERFORMANCE.md) for how it is measured and where the history lives.

## Run it locally

```bash
docker run -d --name pg -p 127.0.0.1:5432:5432 -e POSTGRES_USER=orders -e POSTGRES_PASSWORD=orders \
  -e POSTGRES_DB=orders postgres:16 -c max_connections=250
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python -m scripts.seed_db                 # 20k customers, 4k products, 200k orders, ~800k items
uvicorn stubs.partners:app --port 9000 --workers 2 &
uvicorn app.main:app --port 8000 --workers 4 &
k6 run bench/k6/orders.js                 # RATE=500 DURATION=60s by default
pytest
```

Each API worker caches promotions and volume tiers for 30 seconds by default.
Set `PRICING_RULES_TTL_S` to change how quickly workers pick up catalog changes.
Promotion start and end times still apply to each request.

## Layout

- `app/` the service: `main.py` routes, `pricing.py` pricing engine, `catalog.py` pricing inputs, `partners.py` partner clients
- `migrations/` SQL to run once on existing databases (fresh ones get the schema from `scripts/seed_db.py`)
- `stubs/partners.py` local stand-ins for the inventory, tax and shipping providers
- `scripts/seed_db.py` deterministic seed data (`--scale` to shrink or grow it)
- `bench/k6/orders.js` the benchmark; `bench/report.py` turns its output into the chart data and PR comment; `bench/db_profile.py` compares queries and CPU per request against main
- `.github/workflows/benchmark.yml` tests plus the k6 run on every PR, every merge to main and nightly
