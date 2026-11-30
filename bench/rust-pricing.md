# Rust pricing prototype

The PyO3 extension replaces the promotion-stack subset search, the exponential
part of pricing (up to 255 subsets per line). Python still filters promotions,
sorts and caps candidates, and owns all price calculations and half-even rounding.
Rust receives exact integer cents and returns the winning amount and a bitmask;
ties still prefer fewer promotions, then the first subset in the existing order.

The default is Python. Set `ORDERS_RUST_PRICING=1` before starting the process to
opt in; if the extension is not installed, pricing stays in Python. The exact
Decimal search is also used for fewer than two candidates and inputs outside the
native path's safe Decimal range/context.

## Build and verify

From the repo root, in the virtualenv described in the [README](../README.md):

```sh
pip install 'maturin==1.8.3'
maturin develop --release --manifest-path rust/pricing/Cargo.toml
ORDERS_RUST_PRICING=0 pytest -q
ORDERS_RUST_PRICING=1 pytest -q
ORDERS_RUST_PRICING=1 python -m bench.pricing
```

Local environment: Ubuntu 22.04, 8 vCPUs (Intel Xeon), CPython 3.12.16, optimized
Rust 1.99.1 build. Both test runs passed (17 each) against the full seeded dataset.

## Microbenchmark

Median of seven batches of 1,000 `price_order` calls per engine and scenario,
alternating engine order. Each synthetic order had four lines, 300 promotion
rules and 160 volume tiers; the eligible stack size is per line. Timings include
the Python/Rust boundary and all remaining Python pricing work.

| Eligible stack size | Python µs/order | Rust µs/order | Python orders/s | Rust orders/s | Speedup |
|---:|---:|---:|---:|---:|---:|
| 0 | 116.4 | 116.4 | 8,591 | 8,593 | 1.00× |
| 2 | 135.5 | 135.2 | 7,378 | 7,399 | 1.00× |
| 4 | 180.6 | 144.2 | 5,536 | 6,937 | 1.25× |
| 8 | 1,184.0 | 169.8 | 845 | 5,889 | 6.97× |

## HTTP benchmark (500 req/s offered)

Ran the unmodified `bench/k6/orders.js` with k6 0.54.0, full seed (200k
orders, 799,494 items), Postgres 16.16, four API workers and two partner-stub
workers on the same host. Each run had the default 10 s warm-up and 60 s
steady phase. Only the API was restarted between runs, with the flag off first.

| Steady route | Python p50 / p95 / p99 (ms) | Rust p50 / p95 / p99 (ms) |
|---|---:|---:|
| All | 7,910 / 9,030 / 9,516 | 7,223 / 10,000 / 10,001 |
| Order read | 7,979 / 9,172 / 9,695 | 7,311 / 10,001 / 10,001 |
| Customer history | 7,681 / 8,590 / 8,878 | 6,985 / 10,000 / 10,001 |
| Quote | 7,958 / 8,997 / 9,345 | 7,225 / 10,000 / 10,001 |

Both runs failed the 100 ms p95 target (k6 exit 99) and hit the 1,500 VU cap.
Python dropped 17,960 of 30,000 scheduled steady iterations (about 201 starts/s)
and Rust dropped 17,821 (about 203 starts/s). Steady request errors were 0.16%
and 8.65%, respectively; the Rust run's p95/p99 hit the 10 s timeout. The
endpoint that does not use this pricing engine also hit the timeout at p95.
These are single overloaded runs, not a sustained 500 req/s comparison;
they do not establish that Rust improved or worsened HTTP latency.

## Pricing share of request time

Separately, timed `price_order` and server-side HTTP handling with
`perf_counter_ns` via a local wrapper and middleware. The same 50 requests per
route and engine ran serially against the seed and real partner stubs after five
warm-ups per route. This isolates pricing share at low load, not under saturation.

| Route | Python mean pricing / request (ms) | Python share | Rust mean pricing / request (ms) | Rust share |
|---|---:|---:|---:|---:|
| Order read | 1.100 / 104.97 | 1.05% | 0.358 / 105.05 | 0.34% |
| Customer history | 0 / 17.89 | 0% | 0 / 17.77 | 0% |
| Quote | 1.124 / 120.34 | 0.93% | 0.342 / 119.29 | 0.29% |

Weighted by the 50/20/30 request mix, pricing fell from **0.96% to 0.31%**
of server response time. In the Python run, stack selection averaged 0.79 ms
for order reads and 0.83 ms for quotes (over 70% of pricing time), so this
prototype speeds up pricing but addresses only a small part of request latency.
