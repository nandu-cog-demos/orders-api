# Performance

## Target

p95 under **100 ms** across all endpoints, at a constant **500 req/s**, with under 1% errors.
Each endpoint is also held to p95 < 100 ms on its own.

## How it is measured

`bench/k6/orders.js` replays the production mix (50% order reads skewed to recent orders,
20% order history, 30% quotes of 2-5 lines with a promo code) at a constant arrival rate:
10 s warmup at 100 req/s, then 60 s steady at 500 req/s. Only the steady phase counts.

The `benchmark` workflow runs it on a standard `ubuntu-latest` runner with Postgres, the
partner stubs and the API (4 uvicorn workers) on the same machine:

- **Every PR**: a sticky PR comment with before (latest main) and after numbers.
- **Every merge to main and nightly**: the result is appended to the history on the
  `gh-pages` branch (`dev/bench/data.js`), charted by `github-action-benchmark` at
  `dev/bench/index.html`. A run more than 25% worse than the previous one fails and comments
  on the commit.

The workflow summary and the `k6-results` artifact keep the raw k6 export for each run.

## Partner latency

The stubs return after fixed delays matching the providers' production p50:

| Partner | Call | Delay |
|---|---|---|
| Inventory | `GET /inventory/{sku}`, `POST /inventory/batch` | 15 ms |
| Tax | `POST /tax/quote` | 25 ms |
| Shipping | `POST /shipping/estimate` | 20 ms |

Override with `STUB_INVENTORY_MS`, `STUB_TAX_MS`, `STUB_SHIPPING_MS`.

To start a fresh repo with a nightly history, `bench/backfill_history.py` writes N nightly points into `gh-pages:dev/bench/data.js` from one measured `bench/out/benchmark.json` (download it from the `k6-results` artifact).
