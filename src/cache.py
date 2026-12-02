"""Small thread-safe in-memory cache with a time-to-live (TTL).

Used by the API so expensive, repeated reads (the 7-day anomaly scan, big range queries)
are computed once and then served from memory until the entry expires.
"""
import threading
import time


class TTLCache:
    def __init__(self, ttl_seconds=30, max_entries=64, clock=time.monotonic):
        self.ttl = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._items = {}  # key -> (expires_at, value); dicts keep insertion order
        self._lock = threading.Lock()  # protects _items
        self._compute_lock = threading.Lock()  # one miss is computed at a time (no stampede)
        self.hits = 0
        self.misses = 0

    def get(self, key):
        """Return (found, value). Expired entries count as not found."""
        with self._lock:
            entry = self._items.get(key)
            if entry is not None and entry[0] > self._clock():
                self.hits += 1
                return True, entry[1]
            if entry is not None:
                del self._items[key]
            self.misses += 1
            return False, None

    def set(self, key, value):
        with self._lock:
            self._items.pop(key, None)  # re-insert so it counts as the newest entry
            self._items[key] = (self._clock() + self.ttl, value)
            while len(self._items) > self.max_entries:
                self._items.pop(next(iter(self._items)))  # drop the oldest

    def get_or_compute(self, key, compute):
        """Cached value for key, or compute() it, store it and return it.

        With ttl <= 0 caching is off and compute() runs every time. If compute() raises,
        nothing is cached and the error propagates.
        """
        if self.ttl <= 0:
            return compute()
        found, value = self.get(key)
        if found:
            return value
        with self._compute_lock:
            found, value = self.get(key)  # another thread may have filled it while we waited
            if found:
                return value
            value = compute()
            self.set(key, value)
            return value

    def clear(self):
        with self._lock:
            self._items.clear()
