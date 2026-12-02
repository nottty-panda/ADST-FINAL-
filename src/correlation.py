"""Correlation analysis: turn separate anomaly events into incidents.

When CPU, latency and throughput go wrong in the same few minutes, that is usually one problem,
not three. build_incidents() merges events that overlap in time and explains the combination;
pair_correlations() measures how closely two metrics moved together around the incident.
"""
import math
from datetime import datetime, timedelta
from itertools import combinations

# events closer together than this are one incident (same default as the detector's event gap)
INCIDENT_GAP_MINUTES = 5

# readings before and after an incident that are used to measure how closely two metrics moved together
CORRELATION_PAD_MINUTES = 30

SEVERITY_RANK = {"info": 1, "warning": 2, "critical": 3}

# metric -> the kind of resource it describes (p50 and p95 latency are the same kind of problem)
FAMILIES = {
    "queries_per_sec": "throughput",
    "latency_p50": "latency",
    "latency_p95": "latency",
    "cpu_percent": "cpu",
    "memory_percent": "memory",
    "disk_io_percent": "disk_io",
}

# what a combination of kinds usually means. the first entry whose kinds are all present wins,
# so list the bigger combinations first.
COMBINED_CAUSES = [
    (frozenset({"cpu", "latency", "throughput"}),
     "the database is overloaded: CPU is saturated, queries are slow and throughput is dropping. "
     "Find the heaviest queries (run the query profiler) and check for lock contention"),
    (frozenset({"cpu", "latency"}),
     "CPU is saturated and queries are slowing down: find the heaviest queries (run the query profiler) "
     "and check for missing indexes"),
    (frozenset({"latency", "throughput"}),
     "queries are slow and throughput is dropping: look for lock contention or a long-running query blocking others"),
    (frozenset({"memory", "latency"}),
     "memory pressure is slowing queries: check for a memory leak or an undersized cache"),
    (frozenset({"disk_io", "latency"}),
     "disk contention is slowing queries: check excessive logging, checkpoints or backups"),
    (frozenset({"cpu", "throughput"}),
     "CPU is saturated and throughput dropped: a runaway query or process is starving the database"),
    (frozenset({"cpu", "memory"}),
     "CPU and memory are both high: look for a runaway process or a memory leak"),
]


def _parse(ts):
    return datetime.fromisoformat(ts)


def explain(events):
    """Root cause for a group of events: a combined explanation if we know one, else the individual hints."""
    families = {FAMILIES.get(e["metric"], e["metric"]) for e in events}
    if len(families) > 1:
        for combo, text in COMBINED_CAUSES:
            if combo <= families:
                return text
    causes = []
    for event in events:
        if event["root_cause"] not in causes:
            causes.append(event["root_cause"])
    return "; ".join(causes)


def build_incidents(events, gap_minutes=INCIDENT_GAP_MINUTES):
    """Merge anomaly events that overlap in time (or are within gap_minutes) into incidents, newest first."""
    if not events:
        return []

    ordered = sorted(events, key=lambda e: _parse(e["start"]))
    clusters = [[ordered[0]]]
    cluster_end = _parse(ordered[0]["end"])
    for event in ordered[1:]:
        if _parse(event["start"]) <= cluster_end + timedelta(minutes=gap_minutes):
            clusters[-1].append(event)
            cluster_end = max(cluster_end, _parse(event["end"]))
        else:
            clusters.append([event])
            cluster_end = _parse(event["end"])

    incidents = []
    for group in clusters:
        metrics = sorted({e["metric"] for e in group})
        incidents.append({
            "start": min(group, key=lambda e: _parse(e["start"]))["start"],
            "end": max(group, key=lambda e: _parse(e["end"]))["end"],
            "metrics": metrics,
            "correlated": len(metrics) > 1,
            "severity": max((e["severity"] for e in group), key=lambda s: SEVERITY_RANK.get(s, 0)),
            "event_count": len(group),
            "root_cause": explain(group),
            "correlation": {},
            "events": group,
        })

    incidents.sort(key=lambda i: _parse(i["start"]), reverse=True)
    return incidents


def pearson(xs, ys):
    """Pearson correlation coefficient (-1 to 1). None when it cannot be measured (under 5 points, or a flat series)."""
    n = len(xs)
    if n < 5 or n != len(ys):
        return None
    mean_x, mean_y = sum(xs) / n, sum(ys) / n
    spread_x = sum((x - mean_x) ** 2 for x in xs)
    spread_y = sum((y - mean_y) ** 2 for y in ys)
    if spread_x == 0 or spread_y == 0:
        return None
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return max(-1.0, min(1.0, covariance / math.sqrt(spread_x * spread_y)))


def pair_correlations(db, metrics, start, end, pad_minutes=CORRELATION_PAD_MINUTES):
    """How closely each pair of metrics moved together around an incident.

    Compares the readings that share a timestamp, from pad_minutes before the incident to pad_minutes after it.
    Returns {"cpu_percent~latency_p95": 0.97, ...}; a pair is left out when it cannot be measured.
    """
    window_start = (_parse(start) - timedelta(minutes=pad_minutes)).isoformat()
    window_end = (_parse(end) + timedelta(minutes=pad_minutes)).isoformat()
    series = {name: dict(db.get_metrics(name, window_start, window_end)) for name in metrics}

    result = {}
    for first, second in combinations(sorted(metrics), 2):
        shared = sorted(set(series[first]) & set(series[second]))
        r = pearson([series[first][ts] for ts in shared], [series[second][ts] for ts in shared])
        if r is not None:
            result[f"{first}~{second}"] = round(r, 2)
    return result
