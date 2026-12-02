"""Helpers for long metric ranges: shrink to a point budget, then page through the result."""
import math


def downsample(rows, max_points):
    """Shrink rows [(ts, value), ...] to at most max_points groups.

    Each group keeps its first timestamp, the average value, and the lowest and highest
    reading, so a short spike is still visible in the max. Returns a list of
    (ts, avg, min, max) tuples, or None when the rows already fit and nothing was changed.
    """
    n = len(rows)
    if not max_points or n <= max_points:
        return None
    size = math.ceil(n / max_points)
    out = []
    for i in range(0, n, size):
        chunk = rows[i:i + size]
        values = [v for _, v in chunk]
        out.append((chunk[0][0], sum(values) / len(values), min(values), max(values)))
    return out


def paginate(items, limit, offset):
    """Return (page, next_offset). limit None means everything from offset on.

    next_offset is None on the last page.
    """
    end = len(items) if limit is None else offset + limit
    page = items[offset:end]
    next_offset = end if end < len(items) else None
    return page, next_offset