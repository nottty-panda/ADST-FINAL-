import threading
import time

import pytest

from src.cache import TTLCache


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_second_call_is_served_from_cache():
    cache, calls = TTLCache(ttl_seconds=30), []

    def compute():
        calls.append(1)
        return "value"

    assert cache.get_or_compute("k", compute) == "value"
    assert cache.get_or_compute("k", compute) == "value"
    assert len(calls) == 1
    assert cache.hits == 1


def test_entry_expires_after_ttl():
    clock = FakeClock()
    cache, calls = TTLCache(ttl_seconds=30, clock=clock), []
    compute = lambda: calls.append(1) or len(calls)

    assert cache.get_or_compute("k", compute) == 1
    clock.now += 29
    assert cache.get_or_compute("k", compute) == 1  # still fresh
    clock.now += 2
    assert cache.get_or_compute("k", compute) == 2  # expired, recomputed


def test_different_keys_do_not_share_results():
    cache = TTLCache(ttl_seconds=30)
    assert cache.get_or_compute(("a", 1), lambda: "one") == "one"
    assert cache.get_or_compute(("a", 2), lambda: "two") == "two"


def test_oldest_entry_is_dropped_when_full():
    cache = TTLCache(ttl_seconds=30, max_entries=2)
    for key in ("a", "b", "c"):
        cache.get_or_compute(key, lambda k=key: k)
    assert cache.get("a") == (False, None)
    assert cache.get("c") == (True, "c")


def test_ttl_zero_turns_caching_off():
    cache, calls = TTLCache(ttl_seconds=0), []
    compute = lambda: calls.append(1) or len(calls)
    assert cache.get_or_compute("k", compute) == 1
    assert cache.get_or_compute("k", compute) == 2


def test_errors_are_not_cached():
    cache, calls = TTLCache(ttl_seconds=30), []

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return "ok"

    with pytest.raises(RuntimeError):
        cache.get_or_compute("k", flaky)
    assert cache.get_or_compute("k", flaky) == "ok"


def test_parallel_misses_compute_only_once():
    cache, calls = TTLCache(ttl_seconds=30), []

    def slow():
        calls.append(1)
        time.sleep(0.2)
        return "value"

    threads = [threading.Thread(target=cache.get_or_compute, args=("k", slow)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
