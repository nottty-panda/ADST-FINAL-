"""Pagination and downsampling for long /metrics ranges."""
import json

import pytest
from fastapi.testclient import TestClient

import api.main as main
from src.pagination import downsample, paginate

ROWS = [(f"t{i}", float(i)) for i in range(10)]


# ---------- helpers ----------

def test_downsample_returns_none_when_rows_already_fit():
    assert downsample(ROWS, 10) is None
    assert downsample(ROWS, 50) is None
    assert downsample(ROWS, None) is None


def test_downsample_groups_rows_and_keeps_min_and_max():
    out = downsample(ROWS, 5)
    assert len(out) == 5
    assert out[0] == ("t0", 0.5, 0.0, 1.0)
    assert out[-1] == ("t8", 8.5, 8.0, 9.0)


def test_downsample_never_exceeds_the_budget():
    rows = [(i, float(i)) for i in range(1001)]
    for budget in (2, 7, 100, 999):
        assert len(downsample(rows, budget)) <= budget


def test_downsample_keeps_a_short_spike_visible_in_max():
    rows = [(i, 10.0) for i in range(100)]
    rows[50] = (50, 99.0)
    out = downsample(rows, 10)
    assert max(point[3] for point in out) == 99.0


def test_paginate_pages_and_last_page():
    items = list(range(10))
    assert paginate(items, 4, 0) == ([0, 1, 2, 3], 4)
    assert paginate(items, 4, 8) == ([8, 9], None)
    assert paginate(items, None, 0) == (items, None)
    assert paginate(items, 4, 50) == ([], None)


# ---------- endpoint ----------

@pytest.fixture
def fake_rows(monkeypatch):
    monkeypatch.setattr(main.db, "get_metrics", lambda name, start, end: ROWS)
    main.metrics_cache.clear()


def call(**extra):
    response = main.get_metrics(name="cpu_percent", start="a", end="b", **extra)
    return json.loads(response.body)


def test_metrics_default_response_is_unchanged(fake_rows):
    body = call()
    assert body["count"] == body["total"] == 10
    assert body["data"][0] == {"ts": "t0", "val": 0.0}
    assert body["next_offset"] is None
    assert body["downsampled_from"] is None


def test_metrics_paging(fake_rows):
    body = call(limit=4, offset=4)
    assert [p["val"] for p in body["data"]] == [4.0, 5.0, 6.0, 7.0]
    assert body["count"] == 4 and body["total"] == 10
    assert body["next_offset"] == 8
    assert call(limit=4, offset=8)["next_offset"] is None


def test_metrics_downsampled(fake_rows):
    body = call(max_points=5)
    assert body["count"] == 5
    assert body["downsampled_from"] == 10
    assert body["data"][0] == {"ts": "t0", "val": 0.5, "min": 0.0, "max": 1.0}


def test_metrics_downsample_then_page(fake_rows):
    body = call(max_points=5, limit=2, offset=2)
    assert body["total"] == 5 and body["count"] == 2
    assert body["next_offset"] == 4


def test_different_paging_requests_are_cached_separately(fake_rows):
    first = call(limit=2, offset=0)
    second = call(limit=2, offset=2)
    assert first["data"] != second["data"]


def test_endpoint_rejects_bad_paging_parameters():
    client = TestClient(main.app)
    base = {"name": "cpu_percent", "start": "a", "end": "b"}
    assert client.get("/metrics", params={**base, "limit": 0}).status_code == 422
    assert client.get("/metrics", params={**base, "offset": -1}).status_code == 422
    assert client.get("/metrics", params={**base, "max_points": 1}).status_code == 422