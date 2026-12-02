"""Tests for the benchmark scripts (the numbers they print must be trustworthy)."""
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from scripts.load_test import build_endpoints, percentile, run_load_test, summarize
from scripts.memory_test import analyze, growth_slope_mb_per_min


class TestPercentile:
    def test_nearest_rank_on_1_to_100(self):
        values = list(range(1, 101))
        assert percentile(values, 50) == 50
        assert percentile(values, 95) == 95
        assert percentile(values, 99) == 99

    def test_order_of_input_does_not_matter(self):
        assert percentile([5, 1, 4, 2, 3], 100) == 5

    def test_single_value_and_empty_list(self):
        assert percentile([7], 95) == 7
        assert percentile([], 95) is None

    def test_summarize_reports_all_fields(self):
        s = summarize([10.0, 20.0, 30.0, 40.0])
        assert s["count"] == 4 and s["avg"] == 25.0 and s["max"] == 40.0
        assert summarize([]) is None


def test_endpoints_always_cover_the_last_seven_days():
    metrics_url = [e for e in build_endpoints() if e.startswith("/metrics?")][0]
    start = datetime.fromisoformat(metrics_url.split("start=")[1].split("&")[0])
    end = datetime.fromisoformat(metrics_url.split("end=")[1])
    assert (end - start).days == 7
    assert abs((datetime.now() - end).total_seconds()) < 60


class TestMemorySlope:
    def test_flat_memory_is_not_a_leak(self):
        samples = [(i * 10, 100.0) for i in range(30)]
        assert analyze(samples)["leak_suspected"] is False

    def test_steady_growth_is_a_leak(self):
        samples = [(i * 10, 100 + i * 0.5) for i in range(30)]  # +3 MB/min
        result = analyze(samples)
        assert round(result["slope_mb_per_min"], 2) == 3.0
        assert result["leak_suspected"] is True

    def test_growth_during_warmup_only_is_ignored(self):
        samples = [(i * 10, 100 + min(i, 5) * 10) for i in range(30)]  # grows, then flat
        assert analyze(samples)["leak_suspected"] is False

    def test_too_few_samples_gives_zero_slope(self):
        assert growth_slope_mb_per_min([(0, 100.0), (10, 120.0)]) == 0.0


class _OkHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class TestRunLoadTest:
    def test_measures_real_throughput_against_a_server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            report = run_load_test(f"http://127.0.0.1:{server.server_port}", num_requests=40, workers=4)
        finally:
            server.shutdown()

        assert report["success"] == 40
        assert report["failures"] == {}
        assert report["throughput"] > 0
        assert report["overall"]["p95"] >= report["overall"]["p50"]
        assert set(report["by_endpoint"]) == {"/health", "/metrics", "/metrics/latest", "/anomalies"}

    def test_returns_none_when_api_is_not_running(self):
        assert run_load_test("http://127.0.0.1:1", num_requests=10, workers=2) is None


def test_only_filters_to_a_single_endpoint():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OkHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        report = run_load_test(f"http://127.0.0.1:{server.server_port}", num_requests=20, workers=2, only="/health")
    finally:
        server.shutdown()

    assert list(report["by_endpoint"]) == ["/health"]
    assert report["success"] == 20
