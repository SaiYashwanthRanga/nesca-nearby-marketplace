"""Geocoding via OpenStreetMap Nominatim.

Nominatim usage policy: max 1 request/second, a real User-Agent, cache results.
We enforce all three here so the app stays a polite client.
"""

import asyncio
import math
import os
import time

import httpx

from .cache import TTLCache

NOMINATIM = os.getenv("NOMINATIM_URL", "https://nominatim.openstreetmap.org")
USER_AGENT = os.getenv("APP_USER_AGENT", "NescaNearbyPrototype/0.1 (contact: candidate prototype)")

_cache = TTLCache(ttl_seconds=24 * 3600)
_lock = asyncio.Lock()
_last_call = 0.0


class GeoError(Exception):
    pass


class GeoUnavailable(GeoError):
    """The geocoder could not be reached or refused us (e.g. a cloud IP is rate-limited)."""


async def _throttled_get(client: httpx.AsyncClient, path: str, params: dict) -> httpx.Response:
    global _last_call
    async with _lock:
        wait = 1.05 - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            resp = await client.get(f"{NOMINATIM}{path}", params=params,
                                    headers={"User-Agent": USER_AGENT}, timeout=10)
        finally:
            _last_call = time.monotonic()
    if resp.status_code == 429:
        raise GeoUnavailable("The free geocoder is rate-limiting us. Wait a few seconds and try again.")
    if resp.status_code >= 400:
        raise GeoUnavailable(f"The geocoder refused the request (HTTP {resp.status_code}).")
    return resp


async def geocode(client: httpx.AsyncClient, text: str, bias: tuple[float, float] | None = None) -> dict:
    """Place name -> {lat, lon, label}. Bias toward the user's area when we know it."""
    key = f"fwd:{text.strip().lower()}:{bias and (round(bias[0], 1), round(bias[1], 1))}"
    if (hit := _cache.get(key)) is not None:
        return hit
    params = {"q": text, "format": "jsonv2", "limit": 1, "addressdetails": 0}
    if bias:
        lat, lon = bias
        # ~50 km soft bias box: "Banjara Hills" resolves to Hyderabad if the user is there.
        params["viewbox"] = f"{lon - 0.5},{lat + 0.5},{lon + 0.5},{lat - 0.5}"
    try:
        resp = await _throttled_get(client, "/search", params)
    except httpx.HTTPError as exc:
        raise GeoUnavailable(f"Could not reach the geocoder ({exc.__class__.__name__}).") from exc
    rows = resp.json()
    if not rows:
        raise GeoError(f"Could not find a place called “{text}”. Try adding the city name.")
    row = rows[0]
    result = {"lat": float(row["lat"]), "lon": float(row["lon"]), "label": row.get("display_name", text)}
    _cache.set(key, result)
    return result


async def reverse(client: httpx.AsyncClient, lat: float, lon: float) -> str:
    """Coordinates -> short human label. Falls back to coordinates on failure."""
    key = f"rev:{round(lat, 3)}:{round(lon, 3)}"
    if (hit := _cache.get(key)) is not None:
        return hit
    try:
        resp = await _throttled_get(client, "/reverse", {"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 16})
        addr = resp.json().get("address", {})
        parts = [addr.get(k) for k in ("suburb", "neighbourhood", "city_district", "city", "town", "village", "state")]
        label = ", ".join(dict.fromkeys(p for p in parts if p)) or f"{lat:.4f}, {lon:.4f}"
    except (httpx.HTTPError, GeoError, ValueError):
        return f"{lat:.4f}, {lon:.4f}"
    _cache.set(key, label)
    return label


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))
