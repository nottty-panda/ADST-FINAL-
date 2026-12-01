"""Memory test: sends steady traffic and watches the memory of the API *server* process.

Start the API first (python -m api.main), then, in another terminal:

    python -m scripts.memory_test --duration 300

The server process is found by the port it listens on. If that fails (macOS needs admin
rights to list connections), pass it yourself: --pid 1234.
"""
import argparse
import sys
import time
from datetime import datetime, timedelta

import requests

try:
    import psutil
except ImportError:
    psutil = None

LEAK_SLOPE_MB_PER_MIN = 1.0  # steady growth above this is reported as a possible leak
WARMUP_FRACTION = 0.2  # ignore the first 20% of samples (caches filling up is not a leak)


def find_server_pid(port):
    """PID of the process listening on `port`, or None."""
    try:
        for conn in psutil.net_connections(kind="tcp"):
            if conn.status == psutil.CONN_LISTEN and conn.laddr and conn.laddr.port == port and conn.pid:
                return conn.pid
    except (psutil.AccessDenied, PermissionError):
        return None
    return None


def growth_slope_mb_per_min(samples):
    """Least-squares slope of memory over time, in MB/min. samples = [(seconds, mb), ...]"""
    if len(samples) < 3:
        return 0.0
    xs = [s[0] for s in samples]
    ys = [s[1] for s in samples]
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    denom = sum((x - mean_x) ** 2 for x in xs)
    if denom == 0:
        return 0.0
    slope_per_sec = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denom
    return slope_per_sec * 60


def analyze(samples):
    """Summary of a memory run. Slope is measured after the warm-up period."""
    after_warmup = samples[int(len(samples) * WARMUP_FRACTION):] if len(samples) >= 10 else samples
    slope = growth_slope_mb_per_min(after_warmup)
    return {
        "start_mb": samples[0][1],
        "end_mb": samples[-1][1],
        "peak_mb": max(s[1] for s in samples),
        "slope_mb_per_min": slope,
        "leak_suspected": slope > LEAK_SLOPE_MB_PER_MIN,
    }


def run_memory_test(base_url="http://localhost:8000", port=8000, pid=None, duration_seconds=300, interval_seconds=10):
    if psutil is None:
        print("psutil is not installed (pip install psutil), cannot run the memory test.")
        return None

    pid = pid or find_server_pid(port)
    if pid is None:
        print(f"Could not find a server listening on port {port}. Start the API, or pass --pid.")
        return None
    server = psutil.Process(pid)

    end = datetime.now()
    window = f"start={(end - timedelta(days=7)).isoformat(timespec='seconds')}&end={end.isoformat(timespec='seconds')}"
    endpoints = [
        "/health",
        f"/metrics?name=latency_p95&{window}",
        "/metrics/latest?name=cpu_percent",
        "/anomalies?days=7",
    ]

    print(f"\n=== MEMORY TEST: server pid {pid}, {duration_seconds}s ===\n")
    session = requests.Session()
    samples, sent, errors = [], 0, 0
    started = time.perf_counter()
    next_sample = 0.0

    while True:
        elapsed = time.perf_counter() - started
        if elapsed >= duration_seconds:
            break
        if elapsed >= next_sample:
            mb = server.memory_info().rss / (1024 * 1024)
            samples.append((elapsed, mb))
            print(f"t={elapsed:5.0f}s  requests={sent:6d}  server memory={mb:7.1f}MB")
            next_sample += interval_seconds
        try:
            session.get(f"{base_url}{endpoints[sent % len(endpoints)]}", timeout=10)
        except requests.RequestException:
            errors += 1
        sent += 1

    if len(samples) < 2:
        print("Not enough samples. Use a longer --duration.")
        return None

    result = analyze(samples)
    result.update({"requests": sent, "errors": errors, "duration_s": duration_seconds})
    print(f"\nRequests sent: {sent} ({errors} errors)")
    print(f"Memory: start {result['start_mb']:.1f}MB, end {result['end_mb']:.1f}MB, peak {result['peak_mb']:.1f}MB")
    print(f"Growth after warm-up: {result['slope_mb_per_min']:.2f} MB/min (limit {LEAK_SLOPE_MB_PER_MIN} MB/min)")
    print("POSSIBLE LEAK: memory keeps growing" if result["leak_suspected"] else "OK: memory is stable")

    print("\n--- paste into docs/PERFORMANCE.md ---")
    print(f"- Server process, {duration_seconds}s of steady traffic ({sent} requests): "
          f"{result['start_mb']:.0f}MB at start, {result['end_mb']:.0f}MB at end, peak {result['peak_mb']:.0f}MB")
    print(f"- Growth after warm-up: {result['slope_mb_per_min']:.2f} MB/min")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="Memory test for the anomaly detector API server")
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--pid", type=int, default=None)
    parser.add_argument("--duration", type=int, default=300)
    parser.add_argument("--interval", type=int, default=10)
    args = parser.parse_args(argv)
    return 0 if run_memory_test(args.url, args.port, args.pid, args.duration, args.interval) else 1


if __name__ == "__main__":
    sys.exit(main())
