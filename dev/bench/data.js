window.BENCHMARK_DATA = {
  "lastUpdate": 1796007761222,
  "repoUrl": "https://github.com/nandu-cog-demos/orders-api",
  "entries": {
    "Orders API k6 (500 rps)": [
      {
        "commit": {
          "author": {
            "email": "19442106+Shrinandan-N@users.noreply.github.com",
            "name": "Shrinandan N",
            "username": "Shrinandan-N"
          },
          "committer": {
            "email": "noreply@github.com",
            "name": "GitHub",
            "username": "web-flow"
          },
          "distinct": true,
          "id": "60e94802634c91fa59ab35a8c21bacc203e22519",
          "message": "Merge pull request #1 from nandu-cog-demos/devin/task-14-orders-api-baseline\n\nOrders API service, seed data and k6 benchmark pipeline",
          "timestamp": "2026-11-29T19:00:24-08:00",
          "tree_id": "88d8b4ecdeb91784c9eb24b0e3b8a3879aa5f1f4",
          "url": "https://github.com/nandu-cog-demos/orders-api/commit/60e94802634c91fa59ab35a8c21bacc203e22519"
        },
        "date": 1796007759994,
        "tool": "customSmallerIsBetter",
        "benches": [
          {
            "name": "p95 all endpoints",
            "value": 10006.61,
            "unit": "ms"
          },
          {
            "name": "p95 GET /orders/{id}",
            "value": 10006.51,
            "unit": "ms"
          },
          {
            "name": "p95 GET /customers/{id}/orders",
            "value": 10006.03,
            "unit": "ms"
          },
          {
            "name": "p95 POST /quotes",
            "value": 10007.35,
            "unit": "ms"
          },
          {
            "name": "p50 all endpoints",
            "value": 9996.32,
            "unit": "ms"
          },
          {
            "name": "p99 all endpoints",
            "value": 10021.39,
            "unit": "ms"
          },
          {
            "name": "error rate",
            "value": 99.36,
            "unit": "%"
          },
          {
            "name": "dropped iterations",
            "value": 21038,
            "unit": "count"
          }
        ]
      }
    ]
  }
}