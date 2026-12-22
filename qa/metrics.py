"""Short local read timings via the same Nginx container used by the browser."""

from concurrent.futures import ThreadPoolExecutor
from math import ceil
from statistics import median
from time import perf_counter

import httpx

from app.db import engine

if engine.url.database != "practicum_check":
    raise SystemExit("Disposable QA database required")
paths = [
    "pages/home",
    "pages/projects?limit=100",
    "pages/teams?limit=100",
    "pages/students?limit=100",
    "search?q=Аналитика",
    "meetings?limit=100",
    "statistics",
    "teams/1/overview",
    "project-teams?limit=100",
    "project-teams/1/work",
    "meetings/1",
    "lookups/today",
]
with httpx.Client(base_url="http://client/api/v1/", trust_env=False, timeout=30) as http:
    token = http.post(
        "auth/login", json={"email": "curator@example.com", "password": "Practicum-QA-2026!"}
    )
    http.headers["Authorization"] = "Bearer " + token.raise_for_status().json()["access_token"]

    def fetch(path):
        start = perf_counter()
        response = http.get(path).raise_for_status()
        return (perf_counter() - start) * 1000, len(response.content)

    for path in paths:
        _, length = fetch(path)
        times = [fetch(path)[0] for _ in range(10)]
        print(
            f"{path:30s} median {median(times):6.1f} ms  max {max(times):6.1f} ms   {length:6d} bytes"
        )
    with ThreadPoolExecutor(max_workers=4) as pool:
        times = sorted(ms for ms, size in pool.map(fetch, paths * 5))
        print(
            f"4 simultaneous readers, {len(times)} reads: median {median(times):.1f} ms, "
            f"p95 {times[ceil(0.95 * len(times)) - 1]:.1f} ms, max {max(times):.1f} ms"
        )
