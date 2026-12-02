"""Load test for the API: sends many requests in parallel and reports measured numbers.

Start the API first (python -m api.main), then:

    python -m scripts.load_test --requests 10000 --workers 50

Target from the project spec: 10,000 requests/min (about 167 req/s) with fast responses.
Everything printed here is measured. Nothing is assumed (throughput = requests / real elapsed time).
"""
import argparse
import concurrent.futures
import math
import statistics
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

import requests

TARGET_REQ_PER_SEC = 10_000 / 60  # 10K requests/min
TARGET_P95_MS = 100


def percentile(values, pct):
    """Nearest-rank percentile (pct in 0-100). Returns None for an empty list."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(math.ceil(pct / 100 * len(ordered)), 1)
    return ordered[rank - 1]


def summarize(times_ms):
    """avg / p50 / p95 / p99 / max for a list of response times in ms."""
    if not times_ms:
        return None
    return {
        "count": len(times_ms),
        "avg": statistics.mean(times_ms),
        "p50": percentile(times_ms, 50),
        "p95": percentile(times_ms, 95),
        "p99": percentile(times_ms, 99),
        "max": max(times_ms),
    }


def build_endpoints():
    """The endpoints to hit. The date range is always the last 7 days, so it matches fresh data."""
    end = datetime.now()
    start = end - timedelta(days=7)
    window = f"start={start.isoformat(timespec='seconds')}&end={end.isoformat(timespec='seconds')}"
    return [
        "/health",
        f"/metrics?name=latency_p95&{window}",
        "/metrics/latest?name=cpu_percent",
        "/anomalies?days=7",
    ]


def run_load_test(base_url="http://localhost:8000", num_requests=10000, workers=50, only=None):
    endpoints = build_endpoints()
    if only:  # e.g. only="/health" to measure one endpoint on its own
        endpoints = [e for e in endpoints if e.startswith(only)]
        if not endpoints:
            print(f"No endpoint starts with {only!r}")
            return None
    local = threading.local()

    def get_session():
        # one connection-reusing session per worker thread
        if not hasattr(local, "session"):
            local.session = requests.Session()
        return local.session

    def make_request(endpoint):
        t0 = time.perf_counter()
        try:
            resp = get_session().get(f"{base_url}{endpoint}", timeout=10)
            return endpoint, resp.status_code, (time.perf_counter() - t0) * 1000, None
        except requests.RequestException as exc:
            return endpoint, None, (time.perf_counter() - t0) * 1000, type(exc).__name__

    # fail fast if the API is not running, instead of printing 10,000 errors
    try:
        requests.get(f"{base_url}/health", timeout=3).raise_for_status()
    except requests.RequestException as exc:
        print(f"Cannot reach the API at {base_url} ({type(exc).__name__}). Start it first: python -m api.main")
        return None

    print(f"\n=== LOAD TEST: {num_requests} requests, {workers} parallel workers ===")
    started = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(make_request, (endpoints[i % len(endpoints)] for i in range(num_requests))))
    elapsed = time.perf_counter() - started

    ok = [r for r in results if r[1] == 200]
    failures = Counter(r[3] or f"HTTP {r[1]}" for r in results if r[1] != 200)

    overall = summarize([r[2] for r in ok])
    by_endpoint = {}
    for endpoint in endpoints:
        path = endpoint.split("?")[0]
        by_endpoint[path] = summarize([r[2] for r in ok if r[0] == endpoint])

    throughput = num_requests / elapsed
    report = {
        "requests": num_requests,
        "workers": workers,
        "elapsed_s": elapsed,
        "throughput": throughput,
        "success": len(ok),
        "failures": dict(failures),
        "overall": overall,
        "by_endpoint": by_endpoint,
    }
    print_report(report)
    return report


def print_report(report):
    n, ok = report["requests"], report["success"]
    print(f"\nElapsed: {report['elapsed_s']:.1f}s")
    print(f"Throughput: {report['throughput']:.0f} req/s ({report['throughput'] * 60:.0f} req/min), target {TARGET_REQ_PER_SEC:.0f} req/s")
    print(f"Success: {ok}/{n} ({100 * ok / n:.2f}%)")
    if report["failures"]:
        print(f"Failures: {report['failures']}")

    print("\nResponse times (ms), successful requests only:")
    print(f"  {'endpoint':<18}{'count':>7}{'avg':>9}{'p50':>9}{'p95':>9}{'p99':>9}{'max':>9}")
    rows = [("ALL", report["overall"])] + list(report["by_endpoint"].items())
    for name, s in rows:
        if s is None:
            print(f"  {name:<18}{'no successful requests':>30}")
            continue
        print(f"  {name:<18}{s['count']:>7}{s['avg']:>9.1f}{s['p50']:>9.1f}{s['p95']:>9.1f}{s['p99']:>9.1f}{s['max']:>9.1f}")

    print()
    print(f"{'PASS' if report['throughput'] >= TARGET_REQ_PER_SEC else 'FAIL'}: throughput vs 10K req/min target")
    for name, s in report["by_endpoint"].items():
        if s is not None:
            print(f"{'PASS' if s['p95'] < TARGET_P95_MS else 'FAIL'}: {name} p95 {s['p95']:.1f}ms vs {TARGET_P95_MS}ms target")

    print("\n--- paste into docs/PERFORMANCE.md ---")
    print(f"- {n} requests, {report['workers']} workers: {report['throughput']:.0f} req/s measured over {report['elapsed_s']:.1f}s")
    if report["overall"]:
        o = report["overall"]
        print(f"- Response time (all endpoints): avg {o['avg']:.1f}ms, p95 {o['p95']:.1f}ms, p99 {o['p99']:.1f}ms")
    print(f"- Success rate: {100 * ok / n:.2f}%")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Load test the anomaly detector API")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--requests", type=int, default=10000)
    parser.add_argument("--workers", type=int, default=50)
    parser.add_argument("--only", default=None, help="test a single endpoint, e.g. --only /health")
    args = parser.parse_args(argv)
    report = run_load_test(args.url, args.requests, args.workers, args.only)
    return 0 if report else 1


if __name__ == "__main__":
    sys.exit(main())
