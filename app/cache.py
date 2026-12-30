"""Tiny in-memory TTL cache.

Free public APIs (Nominatim, Overpass) ask clients not to repeat identical
requests. Caching by a normalised key keeps us inside their usage policies and
makes repeated searches instant. In production this would be Redis.
"""

import time
from typing import Any


class TTLCache:
    def __init__(self, ttl_seconds: int, max_items: int = 500):
        self.ttl = ttl_seconds
        self.max_items = max_items
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        hit = self._store.get(key)
        if not hit:
            return None
        expires_at, value = hit
        if time.monotonic() > expires_at:
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any) -> None:
        if len(self._store) >= self.max_items:
            # Drop the entry closest to expiry. Fine at prototype scale.
            oldest = min(self._store, key=lambda k: self._store[k][0])
            self._store.pop(oldest, None)
        self._store[key] = (time.monotonic() + self.ttl, value)
