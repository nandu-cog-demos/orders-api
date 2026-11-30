"""Time price_order for synthetic four-line baskets with varied stack sizes."""

from argparse import ArgumentParser
from datetime import datetime, timedelta
from decimal import Decimal
from statistics import median
from timeit import Timer

from app import pricing


def basket(stack_size):
    now = datetime(2026, 1, 1)
    lines = [
        pricing.Line(f"SKU-{i}", 1, quantity, Decimal(price))
        for i, (quantity, price) in enumerate([(1, "19.95"), (2, "57.46"), (10, "5.99"), (25, "43.01")])
    ]
    promotions = [
        pricing.PromoRule(
            i, None, 1 if i < stack_size else 2, 1, "standard",
            Decimal(i % 7 + 1), Decimal("0"), True, now, now + timedelta(days=1),
        )
        for i in range(300)
    ]
    tiers = [pricing.TierRule(category, quantity, Decimal(pct))
             for category in range(1, 41)
             for quantity, pct in ((10, 2), (25, 4), (50, 6), (100, 9))]
    return lines, "gold", "CA", promotions, tiers, None, now


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--calls", type=int, default=1000, help="order calls per run")
    parser.add_argument("--repeats", type=int, default=7)
    args = parser.parse_args()
    native = pricing._select_stack
    if native is None:
        parser.error("install the native extension and set ORDERS_RUST_PRICING=1")

    print("eligible  Python µs/order  Rust µs/order  Python orders/s  Rust orders/s  Speedup")
    for size in (0, 2, 4, 8):
        order = basket(size)
        samples = ([], [])
        for run in range(args.repeats):
            for engine in (run % 2, 1 - run % 2):
                pricing._select_stack = native if engine else None
                timer = Timer(lambda: pricing.price_order(*order))
                timer.timeit(number=10)
                samples[engine].append(timer.timeit(number=args.calls) / args.calls)
        py, rs = map(median, samples)
        print(f"{size:>8} {py * 1e6:>16.1f} {rs * 1e6:>14.1f} {1 / py:>16.0f} {1 / rs:>14.0f} {py / rs:>7.2f}x")
    pricing._select_stack = native


if __name__ == "__main__":
    main()
