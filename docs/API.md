# API Reference

Base URL: `http://localhost:8000`

Interactive docs (Swagger UI): `http://localhost:8000/docs`

All endpoints are `GET` and return JSON. Timestamps are ISO 8601 strings, for example `2026-12-01T16:14:00`.

## Metric names

`queries_per_sec`, `latency_p50`, `latency_p95`, `cpu_percent`, `memory_percent`, `disk_io_percent`

## Endpoints

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness check |
| `GET /metrics` | Raw values for one metric in a time range |
| `GET /metrics/latest` | Most recent value of one metric |
| `GET /anomalies` | Anomaly events found in the last N days |
| `GET /baseline` | Normal (baseline) values for one metric |

---

## GET /health

Returns `ok` when the API is running.

**Parameters:** none

**Example response**
```json
{"status": "ok"}
```

---

## GET /metrics

Returns every stored value of one metric between `start` and `end`, oldest first.

**Parameters**

| Name | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Metric name |
| `start` | string | yes | Start time, ISO format |
| `end` | string | yes | End time, ISO format |

**Example request**
```
GET /metrics?name=cpu_percent&start=2026-12-01T10:00:00&end=2026-12-01T10:03:00
```

**Example response**
```json
{
  "metric": "cpu_percent",
  "start": "2026-12-01T10:00:00",
  "end": "2026-12-01T10:03:00",
  "count": 3,
  "data": [
    {"ts": "2026-12-01T10:00:00", "val": 52.31},
    {"ts": "2026-12-01T10:01:00", "val": 49.87},
    {"ts": "2026-12-01T10:02:00", "val": 51.04}
  ]
}
```

**Errors**

| Status | When |
|---|---|
| 422 | A required parameter is missing |
| 500 | The database query failed |

An unknown metric name or an empty range is not an error: you get `"count": 0` and `"data": []`.

---

## GET /metrics/latest

Returns the most recent stored value of one metric.

**Parameters**

| Name | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Metric name |

**Example request**
```
GET /metrics/latest?name=latency_p95
| `limit` | integer | no | Page size, 1 to 10000. Omit to get all rows |
| `offset` | integer | no | Rows to skip, 0 or more. Use with `limit` |
| `max_points` | integer | no | Shrink a long range to at most this many points (2 to 10000) |
```

**Example response**
```json
{"metric": "latency_p95", "ts": "2026-12-01T16:14:00", "val": 112.45}
```

**Errors**

| Status | When | Body |
|---|---|---|
| 404 | No data for this metric | `{"detail": "no data for latency_p95"}` |
| 422 | `name` is missing | |

---

## GET /anomalies

Scans the last N days and returns anomaly events, newest first. Consecutive bad readings (no more than 5 minutes apart) are grouped into one event. An event needs at least 5 bad readings, so one-off blips are ignored.

A reading is "bad" when it is at least 20% away from its baseline: 20% or more above baseline for most metrics, and 20% or more below baseline for `queries_per_sec`. The baseline is the average for the same time bucket (business hours or nights) over the scanned window.

**Parameters**

| Name | Type | Required | Default | Description |
|---|---|---|---|---|
| `days` | integer | no | 7 | How many days back to scan (1 to 30) |

**Example request**
```
GET /anomalies?days=7
```

**Example response** (values are illustrative)
```json
{
  "days": 7,
  "count": 3,
  "anomalies": [
    {
      "metric": "queries_per_sec",
      "type": "throughput_drop",
      "start": "2026-12-01T14:10:00",
      "end": "2026-12-01T14:29:00",
      "readings": 20,
      "peak_value": 120.0,
      "baseline_value": 1000.5,
      "deviation_pct": -88.0,
      "severity": "critical",
      "bucket": "business_hours",
      "root_cause": "check for locks"
    },
    {
      "metric": "latency_p95",
      "type": "latency_spike",
      "start": "2026-12-01T10:10:00",
      "end": "2026-12-01T10:39:00",
      "readings": 30,
      "peak_value": 260.0,
      "baseline_value": 115.4,
      "deviation_pct": 125.3,
      "severity": "critical",
      "bucket": "business_hours",
      "root_cause": "check slow queries"
    },
    {
      "metric": "cpu_percent",
      "type": "cpu_spike",
      "start": "2026-12-01T10:10:00",
      "end": "2026-12-01T10:39:00",
      "readings": 30,
      "peak_value": 92.0,
      "baseline_value": 50.2,
      "deviation_pct": 83.3,
      "severity": "critical",
      "bucket": "business_hours",
      "root_cause": "run query profiler"
    }
  ]
}
```

**Event fields**

| Field | Meaning |
|---|---|
| `metric` | Metric that went out of range |
| `type` | `throughput_drop`, `latency_spike`, `cpu_spike`, `memory_spike` or `disk_io_spike` |
| `start`, `end` | First and last bad reading of the event |
| `readings` | Number of bad readings (one per minute) |
| `peak_value` | Worst reading: lowest for `queries_per_sec`, highest for the rest |
| `baseline_value` | Baseline mean for that time bucket |
| `deviation_pct` | How far the peak is from baseline, in percent (negative = below baseline) |
| `severity` | `critical`, `warning` or `info` (see below) |
| `bucket` | `business_hours` (Mon to Fri, 09:00 to 18:00) or `nights` (all other times) |
| `root_cause` | Suggested first thing to check |

**Severity rules**

| Severity | Deviation from baseline |
|---|---|
| `critical` | 50% or more |
| `warning` | 30% to under 50% |
| `info` | 20% to under 30% |

**Root-cause hints**

| Metric | Hint |
|---|---|
| `latency_p50`, `latency_p95` | check slow queries |
| `queries_per_sec` | check for locks |
| `cpu_percent` | run query profiler |
| `memory_percent` | check for memory leak |
| `disk_io_percent` | check excessive logging |

**Errors**

| Status | When |
|---|---|
| 422 | `days` is not between 1 and 30 |
| 500 | The scan failed |

If the stored data is older than the scanned window, the result is empty. Reseed the demo data first (see `docs/DEPLOYMENT.md`).

---

## GET /baseline

Returns what "normal" looks like for one metric, split into business hours and nights.

**Parameters**

| Name | Type | Required | Default | Description |
|---|---|---|---|---|
| `name` | string | yes | | Metric name |
| `days` | integer | no | 7 | History window in days (1 to 30) |

**Example request**
```
GET /baseline?name=cpu_percent&days=7
```

**Example response** (values are illustrative)
```json
{
  "metric": "cpu_percent",
  "days": 7,
  "baseline": {
    "business_hours": {"mean": 50.2, "std": 9.1, "min": 32.0, "max": 68.4, "count": 2700},
    "nights": {"mean": 35.4, "std": 6.2, "min": 23.0, "max": 47.8, "count": 7381}
  }
}
```

`min` and `max` are the expected range: the mean minus and plus two standard deviations (`min` is never below 0). If a bucket has no data, `mean` and `min` and `max` are `null` and `count` is 0.
**Long ranges**

`max_points` splits the range into equal groups and returns one point per group:
the average as `val`, plus the group's lowest and highest reading as `min` and `max`,
so a short spike is still visible. `limit` and `offset` page through the result
(after any shrinking).

```
GET /metrics?name=cpu_percent&start=...&end=...&max_points=2000
GET /metrics?name=cpu_percent&start=...&end=...&limit=500&offset=1000
```

Extra fields in every response:

| Field | Meaning |
|---|---|
| `total` | Rows available to page through (after any shrinking) |
| `count` | Rows in this response |
| `offset`, `limit` | The paging values that were used |
| `next_offset` | Offset for the next page, or `null` on the last page |
| `downsampled_from` | Number of raw rows before shrinking, or `null` if not shrunk |

**Errors**

| Status | When | Body |
|---|---|---|
| 404 | Unknown metric name | `{"detail": "unknown metric foo, expected one of [...]"}` |
| 422 | `name` is missing, or `days` is not between 1 and 30 | |