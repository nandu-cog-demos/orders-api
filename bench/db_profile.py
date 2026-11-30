"""Queries and CPU per request for each endpoint, plus a hash of every response.

    python bench/db_profile.py run [--app-dir ../base] --out bench/out/profile-pr.json
    python bench/db_profile.py compare bench/out/profile-main.json bench/out/profile-pr.json

`run` replays a fixed, seeded request mix (same shape as bench/k6/orders.js) in-process, one
request at a time, against the seeded database. Partner calls are replaced with deterministic
fakes, so the numbers are the service's own database and Python work. `--app-dir` points at
another checkout (e.g. main) so both sides replay identical requests and can be compared.
"""

import argparse
import hashlib
import inspect
import json
import os
import random
import statistics
import sys
import time
import zlib
from decimal import Decimal
from pathlib import Path

ENDPOINTS = ["get_order", "customer_orders", "create_quote"]
LABELS = {
    "get_order": "GET /orders/{id}",
    "customer_orders": "GET /customers/{id}/orders",
    "create_quote": "POST /quotes",
}


def requests_mix(n: int, seed: int) -> list[tuple[str, str, str, dict | None]]:
    rng = random.Random(seed)
    orders = int(os.getenv("N_ORDERS", "200000"))
    customers = int(os.getenv("N_CUSTOMERS", "20000"))
    products = int(os.getenv("N_PRODUCTS", "4000"))
    out = []
    for _ in range(n):
        r = rng.random()
        if r < 0.5:
            oid = orders - int(orders * rng.random() ** 3)
            out.append(("get_order", "GET", f"/orders/{oid}", None))
        elif r < 0.7:
            out.append(("customer_orders", "GET", f"/customers/{rng.randint(1, customers // 4)}/orders?limit=10", None))
        else:
            items = [
                {"sku": f"SKU-{rng.randint(1, products):05d}", "quantity": rng.choice([1, 2, 5, 10, 25])}
                for _ in range(1 + rng.randint(1, 4))
            ]
            body = {"customer_id": rng.randint(1, customers), "items": items,
                    "promo_codes": [f"PROMO{rng.randint(1, 400):03d}"]}
            out.append(("create_quote", "POST", "/quotes", body))
    return out


def fake_partners(partners) -> None:
    """Swap in deterministic partner fakes, matching sync (one call per SKU) or async (batched) clients."""
    cents = Decimal("0.01")

    def available(sku, q):
        return (zlib.crc32(sku.encode()) + q) % 7 != 0

    def tax(region, amount, classes):
        return {"tax": str((Decimal(amount) * Decimal("0.08")).quantize(cents))}

    def shipping(region, w):
        return {"cost": str((5 + Decimal(w) / 2).quantize(cents)), "days": 3}

    if inspect.iscoroutinefunction(partners.quote_tax):
        async def check_inventory_batch(_client, items):
            return [available(sku, q) for sku, q in items]

        async def quote_tax(_client, *args):
            return tax(*args)

        async def estimate_shipping(_client, *args):
            return shipping(*args)

        partners.check_inventory_batch = check_inventory_batch
        partners.quote_tax = quote_tax
        partners.estimate_shipping = estimate_shipping
    else:
        partners.check_inventory = lambda sku, q: {"sku": sku, "available": available(sku, q)}
        partners.quote_tax = tax
        partners.estimate_shipping = shipping


def run(args) -> None:
    sys.path.insert(0, str(Path(args.app_dir).resolve()))
    from fastapi.testclient import TestClient
    from sqlalchemy import event

    from app import main
    from app.db import engine

    fake_partners(main.partners)
    queries = 0

    @event.listens_for(engine, "before_cursor_execute")
    def _count(*_):
        nonlocal queries
        queries += 1

    with TestClient(main.app) as client:  # runs the app lifespan, if any
        for _, method, url, body in requests_mix(args.warmup, args.seed + 1):
            client.request(method, url, json=body)

        stats = {e: {"queries": [], "cpu_ms": [], "wall_ms": []} for e in ENDPOINTS}
        digests = {e: hashlib.sha256() for e in ENDPOINTS}
        for endpoint, method, url, body in requests_mix(args.requests, args.seed):
            q0, c0, t0 = queries, time.process_time(), time.perf_counter()
            resp = client.request(method, url, json=body)
            wall, cpu = time.perf_counter() - t0, time.process_time() - c0
            s = stats[endpoint]
            s["queries"].append(queries - q0)
            s["cpu_ms"].append(cpu * 1000)
            s["wall_ms"].append(wall * 1000)
            digests[endpoint].update(f"{method} {url} {resp.status_code}\n".encode() + resp.content + b"\n")

    result = {}
    for e in ENDPOINTS:
        s = stats[e]
        result[e] = {
            "requests": len(s["queries"]),
            "queries_per_req": round(statistics.fmean(s["queries"]), 2),
            "max_queries": max(s["queries"]),
            "cpu_ms_per_req": round(statistics.fmean(s["cpu_ms"]), 2),
            "wall_p50_ms": round(statistics.median(s["wall_ms"]), 2),
            "wall_p95_ms": round(statistics.quantiles(s["wall_ms"], n=20)[-1], 2),
            "responses_sha256": digests[e].hexdigest(),
        }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


def change(before: float, after: float) -> str:
    return f"{(after - before) / before * 100:+.0f}%" if before else ""


def compare(args) -> None:
    before = json.loads(Path(args.before).read_text())
    after = json.loads(Path(args.after).read_text())
    lines = [
        "",
        f"### Queries and CPU per request: {args.before_label} vs this PR",
        "",
        "| Endpoint | Queries (main → PR) | Change | CPU ms/req (main → PR) | Change | Responses |",
        "|---|---|---|---|---|---|",
    ]
    for e in ENDPOINTS:
        b, a = before[e], after[e]
        same = "identical" if b["responses_sha256"] == a["responses_sha256"] else "**differ**"
        lines.append(
            f"| {LABELS[e]} | {b['queries_per_req']:g} → {a['queries_per_req']:g} | {change(b['queries_per_req'], a['queries_per_req'])} "
            f"| {b['cpu_ms_per_req']:.1f} → {a['cpu_ms_per_req']:.1f} | {change(b['cpu_ms_per_req'], a['cpu_ms_per_req'])} "
            f"| {same} ({a['requests']}) |"
        )
    lines += [
        "",
        "Same seeded request mix replayed in-process, one request at a time, with deterministic partner fakes, "
        "against this run's database. CPU is the Python process only.",
    ]
    print("\n".join(lines))


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--app-dir", default=".")
    r.add_argument("--requests", type=int, default=1000)
    r.add_argument("--warmup", type=int, default=200)
    r.add_argument("--seed", type=int, default=7)
    r.add_argument("--out", default="bench/out/profile.json")
    c = sub.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--before-label", default="main")
    args = parser.parse_args()
    run(args) if args.cmd == "run" else compare(args)


if __name__ == "__main__":
    main()
