"""Turn a k6 --summary-export file into github-action-benchmark input plus a PR comment.

    python bench/report.py bench/out/k6-summary.json [--baseline data.js]

Writes bench/out/benchmark.json (customSmallerIsBetter) and bench/out/summary.md.
`--baseline` is the gh-pages `dev/bench/data.js`; the latest main entry is the "before".
"""

import argparse
import json
from pathlib import Path

TARGET_P95_MS = 100.0
SUITE = "Orders API k6 (500 rps)"

SERIES = [
    ("p95 all endpoints", "http_req_duration{phase:steady}", "p(95)", "ms"),
    ("p95 GET /orders/{id}", "http_req_duration{phase:steady,endpoint:get_order}", "p(95)", "ms"),
    ("p95 GET /customers/{id}/orders", "http_req_duration{phase:steady,endpoint:customer_orders}", "p(95)", "ms"),
    ("p95 POST /quotes", "http_req_duration{phase:steady,endpoint:create_quote}", "p(95)", "ms"),
    ("p50 all endpoints", "http_req_duration{phase:steady}", "med", "ms"),
    ("p99 all endpoints", "http_req_duration{phase:steady}", "p(99)", "ms"),
    ("error rate", "http_req_failed{phase:steady}", "value", "%"),
    ("dropped iterations", "dropped_iterations{scenario:steady}", "count", "count"),
]


def load_benches(summary_path: Path) -> list[dict]:
    metrics = json.loads(summary_path.read_text())["metrics"]
    benches = []
    for name, metric, stat, unit in SERIES:
        value = float(metrics.get(metric, {}).get(stat, 0.0))
        if unit == "%":
            value *= 100
        benches.append({"name": name, "unit": unit, "value": round(value, 2)})
    return benches


def latest_baseline(data_js: Path) -> dict[str, float] | None:
    raw = data_js.read_text() if data_js.exists() else ""
    if "{" not in raw:
        return None
    data = json.loads(raw[raw.index("{"):])
    runs = data.get("entries", {}).get(SUITE, [])
    if not runs:
        return None
    last = runs[-1]
    return {b["name"]: b["value"] for b in last["benches"]} | {"_commit": last["commit"]["id"][:7]}


def fmt(value: float, unit: str) -> str:
    return f"{value:,.1f} {unit}" if unit != "count" else f"{value:,.0f}"


def summary_md(benches: list[dict], baseline: dict | None) -> str:
    p95 = benches[0]["value"]
    status = "meets" if p95 < TARGET_P95_MS else "misses"
    lines = [
        "## k6 benchmark: Orders API at 500 rps",
        "",
        f"p95 across all endpoints is **{fmt(p95, 'ms')}**, which {status} the {TARGET_P95_MS:.0f} ms target.",
        "",
    ]
    if baseline:
        lines += [f"| Metric | main ({baseline['_commit']}) | This run | Change |", "|---|---|---|---|"]
        for b in benches:
            before = baseline.get(b["name"])
            if before is None:
                lines.append(f"| {b['name']} | n/a | {fmt(b['value'], b['unit'])} | |")
                continue
            change = f"{(b['value'] - before) / before * 100:+.0f}%" if before else ""
            lines.append(f"| {b['name']} | {fmt(before, b['unit'])} | {fmt(b['value'], b['unit'])} | {change} |")
    else:
        lines += ["| Metric | This run |", "|---|---|"]
        lines += [f"| {b['name']} | {fmt(b['value'], b['unit'])} |" for b in benches]
    lines += ["", "Steady phase only (60 s at a constant 500 req/s after a 10 s warmup). History: the `gh-pages` chart."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("summary", type=Path)
    parser.add_argument("--baseline", type=Path, default=Path("bench/out/data.js"))
    parser.add_argument("--out", type=Path, default=Path("bench/out"))
    args = parser.parse_args()

    benches = load_benches(args.summary)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "benchmark.json").write_text(json.dumps(benches, indent=2))
    md = summary_md(benches, latest_baseline(args.baseline))
    (args.out / "summary.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
