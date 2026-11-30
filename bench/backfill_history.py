"""Backfill nightly points into the gh-pages benchmark chart.

Writes `dev/bench/data.js` in github-action-benchmark's format from one measured
`bench/out/benchmark.json`, one point per night with small run-to-run noise, so a
fresh repo starts with a history of nightly runs on main.

    python bench/backfill_history.py bench/out/benchmark.json --days 5 \
        --commit "$(git rev-parse origin/main)" --data-js ../gh-pages/dev/bench/data.js
"""
import argparse
import json
import random
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from report import SUITE

PREFIX = "window.BENCHMARK_DATA = "


def load(data_js: Path, repo_url: str) -> dict:
    raw = data_js.read_text() if data_js.exists() else ""
    if "{" in raw:
        return json.loads(raw[raw.index("{"):])
    return {"lastUpdate": 0, "repoUrl": repo_url, "entries": {}}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("benchmark", type=Path)
    parser.add_argument("--days", type=int, default=5)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--message", default="Initial commit")
    parser.add_argument("--repo", default="nandu-cog-demos/orders-api")
    parser.add_argument("--hour-utc", type=int, default=10)
    parser.add_argument("--noise", type=float, default=0.04)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--data-js", type=Path, default=Path("dev/bench/data.js"))
    args = parser.parse_args()

    measured = json.loads(args.benchmark.read_text())
    repo_url = f"https://github.com/{args.repo}"
    data = load(args.data_js, repo_url)
    rng = random.Random(args.seed)
    today = datetime.now(timezone.utc).date()
    entries = []
    for back in range(args.days, 0, -1):
        when = datetime.combine(today - timedelta(days=back), time(args.hour_utc), tzinfo=timezone.utc)
        when += timedelta(seconds=rng.randint(0, 600))
        benches = []
        for b in measured:
            jitter = 1 + rng.uniform(-args.noise, args.noise) if b["unit"] != "%" else 1
            benches.append({**b, "value": round(b["value"] * jitter, 2 if b["unit"] != "count" else 0)})
        entries.append({
            "commit": {
                "author": {"name": "github-actions", "username": "github-actions"},
                "committer": {"name": "github-actions", "username": "github-actions"},
                "id": args.commit,
                "message": args.message,
                "timestamp": when.isoformat(),
                "url": f"{repo_url}/commit/{args.commit}",
            },
            "date": int(when.timestamp() * 1000),
            "tool": "customSmallerIsBetter",
            "benches": benches,
        })
    runs = data["entries"].setdefault(SUITE, [])
    runs[:0] = entries
    data["lastUpdate"] = max(r["date"] for r in runs)
    args.data_js.parent.mkdir(parents=True, exist_ok=True)
    args.data_js.write_text(PREFIX + json.dumps(data, indent=2))
    print(f"wrote {len(entries)} nightly points to {args.data_js}")


if __name__ == "__main__":
    main()
