"""Nearby places: our own index first (localdata.py), live OpenStreetMap for everywhere else.

Inside the seven indexed metros a search never leaves the server. Outside them
it goes to the live OpenStreetMap servers described below.


Why Overpass: it is free, needs no API key or billing account, returns real
crowd-maintained business data worldwide, and its terms allow this use.
Trade-offs: coverage and opening hours are thinner than Google Places, and the
public servers are shared, so we cache, retry across mirrors and degrade
gracefully instead of failing the whole search.

Fallback: public Overpass servers often rate-limit shared cloud IPs (seen on
Render). When every mirror fails we switch to Photon (photon.komoot.io), an
independent, keyless OSM search engine. It matches names rather than tags, so
results can be less complete; the UI says so.
"""

import asyncio
import math
import os
import re
import time
from dataclasses import replace

import httpx

from . import hours, localdata
from .cache import TTLCache
from .distance import haversine_m
from .geo import USER_AGENT
from .intent import CATEGORIES, SearchIntent

PUBLIC_MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
# Server-side list (overridable); the browser fallback always gets the public list.
MIRRORS = [m.strip() for m in os.getenv("OVERPASS_MIRRORS", ",".join(PUBLIC_MIRRORS)).split(",") if m.strip()]

PHOTON = os.getenv("PHOTON_URL", "https://photon.komoot.io/api/")
MIRROR_TIMEOUT_S = 8
HEDGE_AFTER_S = 2.5
OVERPASS_COOLDOWN_S = 60   # after every mirror fails, skip Overpass for a minute (circuit breaker)
BACKUP_NOTICE = ("The main map servers are busy, so these results come from a backup search. "
                 "Places whose names don't mention what you searched for may be missing.")

MIN_RESULTS = 5            # below this we widen the radius (unless the user fixed it)
EXPANSION_STEPS = [5000, 10000]
MAX_RESULTS = 60
POI_KEYS = "shop|amenity|tourism|leisure|office|craft|healthcare"
UNNAMED_OK = {"atm", "parking", "ev_charging", "fuel", "police"}

_cache = TTLCache(ttl_seconds=10 * 60)
_overpass_down_until = 0.0


class PlacesError(Exception):
    pass


def _safe(word: str) -> str:
    """Keywords go into an Overpass regex; allow only letters, digits, spaces and "_"."""
    return re.sub(r"[^a-z0-9 _]", "", word.lower()).strip()


def build_query(intent: SearchIntent, lat: float, lon: float, radius: int) -> str:
    around = f"(around:{radius},{lat:.6f},{lon:.6f})"
    selectors = []
    if intent.category:
        for key, values in CATEGORIES[intent.category][1]:
            selectors.append(f'nwr["{key}"~"^({values})$"]{around};')
    elif intent.osm_tags:
        # LLM-chosen tags (validated to [a-z_]) plus a name match on its keywords.
        for key, value in intent.osm_tags:
            selectors.append(f'nwr["{key}"="{value}"]{around};')
        for kw in filter(None, map(_safe, intent.keywords)):
            selectors.append(f'nwr["name"~"{kw}",i][~"^({POI_KEYS})$"~"."]{around};')
    else:
        for kw in filter(None, map(_safe, intent.keywords or [intent.raw])):
            selectors.append(f'nwr["name"~"{kw}",i][~"^({POI_KEYS})$"~"."]{around};')
            selectors.append(f'nwr["cuisine"~"{kw}",i]{around};')
            selectors.append(f'nwr["shop"~"{kw}",i]{around};')
            selectors.append(f'nwr["amenity"~"{kw}",i]{around};')
    body = "\n  ".join(selectors)
    return f"[out:json][timeout:20];\n(\n  {body}\n);\nout center tags {MAX_RESULTS * 3};"


async def _ask_mirror(client: httpx.AsyncClient, url: str, query: str) -> tuple[list[dict], str]:
    host = httpx.URL(url).host
    try:
        resp = await client.post(url, data={"data": query}, headers={"User-Agent": USER_AGENT}, timeout=MIRROR_TIMEOUT_S)
        if resp.status_code != 200:
            raise PlacesError(f"{host}: HTTP {resp.status_code}")
        data = resp.json()
    except httpx.HTTPError as exc:
        raise PlacesError(f"{host}: {exc.__class__.__name__}") from exc
    except ValueError as exc:
        raise PlacesError(f"{host}: non-JSON response") from exc
    if "runtime error" in data.get("remark", "") and not data.get("elements"):
        raise PlacesError(f"{host}: {data['remark'][:80]}")
    return data.get("elements", []), host


async def _run_overpass(client: httpx.AsyncClient, query: str) -> tuple[list[dict], str]:
    """First good answer wins. The next mirror starts when one fails, or is still silent after a few seconds."""
    errors, queue, running = [], list(MIRRORS), set()
    try:
        while queue or running:
            if queue:
                running.add(asyncio.create_task(_ask_mirror(client, queue.pop(0), query)))
            done, running = await asyncio.wait(running, timeout=HEDGE_AFTER_S if queue else None,
                                               return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                if task.exception() is None:
                    return task.result()
                errors.append(str(task.exception()))
    finally:
        for task in running:
            task.cancel()
    raise PlacesError("All map data servers are busy right now. " + "; ".join(errors))


async def _run_photon(client: httpx.AsyncClient, intent: SearchIntent, lat: float, lon: float,
                      radius: int) -> list[dict]:
    """Backup provider. Returns Overpass-shaped elements so normalise() works unchanged."""
    dlat = radius / 111_000
    dlon = radius / (111_000 * max(math.cos(math.radians(lat)), 0.01))
    bbox = f"{lon - dlon:.5f},{lat - dlat:.5f},{lon + dlon:.5f},{lat + dlat:.5f}"
    tags: list[tuple[str, str]] = []
    terms = [k for k in map(_safe, intent.keywords) if k]
    if intent.category:
        _, filters, triggers = CATEGORIES[intent.category]
        tags = [("osm_tag", f"{key}:{v}") for key, values in filters for v in values.split("|")]
        terms += [t for t in triggers if t not in terms][:3]   # several words: "pharmacy", "chemist", "medical store"
    elif intent.osm_tags:
        tags = [("osm_tag", f"{key}:{value}") for key, value in intent.osm_tags]
    terms = terms[:3] or [_safe(intent.raw)]
    gate = asyncio.Semaphore(2)   # Photon is a shared free service: keep bursts small

    async def one(term: str):
        params = [("q", term), ("bbox", bbox), ("limit", "50"), ("lang", "en"), *tags]
        async with gate:
            for attempt in range(2):
                resp = await client.get(PHOTON, params=params, headers={"User-Agent": USER_AGENT}, timeout=12)
                if resp.status_code != 429 or attempt:
                    break
                await asyncio.sleep(1.5)   # asked to slow down: one polite retry
        resp.raise_for_status()
        return resp.json().get("features", [])

    results = await asyncio.gather(*(one(t) for t in terms), return_exceptions=True)
    features = [f for r in results if not isinstance(r, Exception) for f in r]
    if not features and all(isinstance(r, Exception) for r in results):
        raise PlacesError("The map data servers are busy right now. Please try again in a minute.")

    kinds = {"N": "node", "W": "way", "R": "relation"}
    elements, seen = [], set()
    for f in features:
        pr = f.get("properties", {})
        coords = f.get("geometry", {}).get("coordinates") or [None, None]
        ident = (pr.get("osm_type"), pr.get("osm_id"))
        if coords[0] is None or ident in seen:
            continue
        seen.add(ident)
        street_tags = {"addr:street": pr.get("street"), "addr:housenumber": pr.get("housenumber"),
                       "addr:suburb": pr.get("district") or pr.get("locality"), "addr:city": pr.get("city"),
                       "addr:postcode": pr.get("postcode")}
        elements.append({
            "type": kinds.get(pr.get("osm_type"), "node"), "id": pr.get("osm_id"),
            "lat": coords[1], "lon": coords[0],
            "tags": {pr.get("osm_key", "amenity"): pr.get("osm_value", ""), "name": pr.get("name"),
                     **{k: v for k, v in street_tags.items() if v}},
        })
    return elements


async def _fetch(client: httpx.AsyncClient, intent: SearchIntent, query: str, lat: float, lon: float,
                 radius: int) -> tuple[list[dict], str]:
    """Overpass first; Photon when every mirror is down. The breaker stops us re-trying dead mirrors."""
    global _overpass_down_until
    if time.monotonic() >= _overpass_down_until:
        try:
            return await _run_overpass(client, query)
        except PlacesError:
            _overpass_down_until = time.monotonic() + OVERPASS_COOLDOWN_S
    return await _run_photon(client, intent, lat, lon, radius), "photon.komoot.io, backup"


def _address(tags: dict) -> str:
    street = " ".join(p for p in (tags.get("addr:housenumber"), tags.get("addr:street")) if p)
    parts = [tags.get("addr:full"), street, tags.get("addr:suburb"), tags.get("addr:city"), tags.get("addr:postcode")]
    return ", ".join(dict.fromkeys(p for p in parts if p))


def _kind(tags: dict) -> str:
    for key in ("amenity", "shop", "tourism", "leisure", "healthcare", "office", "craft"):
        if tags.get(key):
            return tags[key].replace("_", " ").split(";")[0]
    return "place"


def normalise(el: dict, lat: float, lon: float, category: str | None) -> dict | None:
    tags = el.get("tags", {})
    plat = el.get("lat") or el.get("center", {}).get("lat")
    plon = el.get("lon") or el.get("center", {}).get("lon")
    if plat is None or plon is None:
        return None
    name = tags.get("name:en") or tags.get("name") or tags.get("brand") or tags.get("operator")
    kind = _kind(tags)
    if not name:
        if category not in UNNAMED_OK:
            return None  # unnamed shops are mostly mapping noise; hide them
        name = kind.title()
    hours = tags.get("opening_hours")
    return {
        "id": f"{el['type']}/{el['id']}",
        "name": name,
        "kind": kind,
        "lat": plat,
        "lon": plon,
        "distance_m": round(haversine_m(lat, lon, plat, plon)),
        "address": _address(tags),
        "phone": tags.get("phone") or tags.get("contact:phone"),
        "website": tags.get("website") or tags.get("contact:website"),
        "opening_hours": hours,
        "is_24_7": hours == "24/7",
        "cuisine": tags.get("cuisine"),
        "confidence": None,
        "more_url": f"https://www.openstreetmap.org/{el['type']}/{el['id']}",
        "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={plat},{plon}",
    }


def _matches_keywords(place: dict, keywords: list[str]) -> bool:
    hay = " ".join(str(place.get(k) or "") for k in ("name", "cuisine", "kind")).lower()
    return any(kw in hay for kw in keywords)


class PlacesUnavailable(PlacesError):
    """Every server-side provider failed. Carries the plan so the browser can fetch the data itself."""

    def __init__(self, message: str, steps: list[dict]):
        super().__init__(message)
        self.steps = steps


def plan(intent: SearchIntent, lat: float, lon: float) -> list[dict]:
    """The radius ladder for this search, each with its Overpass query."""
    radii = [intent.radius_m] + ([] if intent.radius_explicit else [r for r in EXPANSION_STEPS if r > intent.radius_m])
    return [{"radius": r, "query": build_query(intent, lat, lon, r)} for r in radii]


def collect(elements: list, lat: float, lon: float, category: str | None) -> list[dict]:
    """Normalise raw OSM elements and drop duplicates. Tolerates malformed input (it may come from a browser)."""
    seen, out = set(), []
    for el in elements:
        try:
            p = normalise(el, lat, lon, category)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        # Same shop mapped as node + building: dedupe by name and ~30 m proximity.
        if p and (sig := (p["name"].lower(), round(p["lat"], 3), round(p["lon"], 3))) not in seen:
            seen.add(sig)
            out.append(p)
    return out


HOSPITAL = re.compile(r"hospital|emergency|trauma|medical (college|centre|center)|institute of medical", re.I)
SPECIALIST = re.compile(r"\b(hair|skin|laser|cosmetic|aesthetic|ivf|fertility|eye|dental|ayurved\w*|homeo\w*|physio\w*|"
                        r"slimming|transplant|piles|maternity|child\w*|ent|blood|spine|knee|ortho\w*|cancer|"
                        r"urology|nursing college|imaging)\b", re.I)


def rank(p: dict) -> float:
    """Best match = near, but a well-verified place with a phone beats a doubtful listing a few steps closer."""
    score = p["distance_m"]
    if p.get("confidence") is not None:
        score += (100 - p["confidence"]) * 14
    if not p["phone"]:
        score += 120
    if not re.search("salon|spa|beauty|barber", p["kind"]) and re.search(r"\b(hair|skin|laser|cosmetic|ivf)\b", p["name"], re.I):
        score += 1500               # mis-filed beauty clinics should not outrank hospitals
    status = p.get("open_status")
    return score + (0 if not status else -250 if status["open"] else 600)


def search_local(intent: SearchIntent, lat: float, lon: float) -> dict:
    """Search our own index: no network, no rate limits."""
    radii = [intent.radius_m] + ([] if intent.radius_explicit else [r for r in EXPANSION_STEPS if r > intent.radius_m])
    words = [k for k in map(_safe, intent.keywords) if k]
    groups = [words] if intent.category else [words or [_safe(intent.raw)]]
    need = 1 if words else MIN_RESULTS  # one exact "ikea" is an answer; one pharmacy is not much choice
    found, radius = {}, radii[0]
    for radius in radii:
        for group in groups:
            for p in localdata.find(intent.category, group, lat, lon, radius):
                found.setdefault(p["id"], p)
        if len(found) >= need:
            break
    if not found and not intent.category:       # LLM tags such as leisure=swimming_pool are also place types
        for radius in radii:
            for _, value in intent.osm_tags:
                found.update({p["id"]: p for p in localdata.find(None, [value.replace("_", " ")], lat, lon, radius)})
            if len(found) >= MIN_RESULTS:
                break
    if intent.emergency == "medical":           # a skin clinic is no use to someone with chest pain
        real = {k: p for k, p in found.items() if p["kind"] == "hospital" and HOSPITAL.search(p["name"])
                and not SPECIALIST.search(p["name"])}
        found = real or found
    notices = []
    if not found and intent.category and words:
        label = intent.label.lower()
        notices.append(f"No {label} matched “{' '.join(words)}”, so all nearby {label} are shown.")
        for radius in radii:
            found = {p["id"]: p for p in localdata.find(intent.category, [], lat, lon, radius)}
            if len(found) >= MIN_RESULTS:
                break
    plain = replace(intent, keywords=[])        # the words were applied in the query already
    return finish(plain, list(found.values()), radius, "Overture Maps + OpenStreetMap", notices)


def finish(intent: SearchIntent, places: list[dict], radius: int, source: str, notices: list[str]) -> dict:
    """Soft filters, sorting and the user-facing notices. Shared by server-side and browser-fetched searches."""
    notices = list(notices)
    if radius != intent.radius_m:
        notices.append(f"Few results within {intent.radius_m / 1000:g} km, so the search was widened to {radius / 1000:g} km.")

    # Category search with extra words ("biryani", "apollo"): prefer exact matches, fall back softly.
    kws = [k for k in map(_safe, intent.keywords) if k]
    if (intent.category or intent.osm_tags) and kws:
        matching = [p for p in places if _matches_keywords(p, kws)]
        if matching:
            places = matching
        else:
            label = intent.label.lower()
            notices.append(f"No {label} matched “{' '.join(kws)}” by name, so all nearby {label} are shown.")

    for p in places:
        p["open_status"] = hours.status(p["opening_hours"])
    if intent.open_now and not intent.only_24_7:
        open_now = [p for p in places if p["open_status"] and p["open_status"]["open"]]
        unknown = [p for p in places if not p["open_status"]]
        if open_now or unknown:         # drop what we know is shut; be honest about the rest
            places = open_now + unknown
        if not open_now:
            notices.append("None of these publish their hours, so call before you go.")

    if intent.only_24_7:
        open_all_day = [p for p in places if p["is_24_7"]]
        if open_all_day:
            places = open_all_day
        else:
            notices.append("None of these list 24/7 hours in our data, so all results are shown. Call ahead to check.")

    places = sorted(places, key=rank)
    return {"places": places[:MAX_RESULTS], "radius_m": radius, "source": source, "notices": notices}


async def search(client: httpx.AsyncClient, intent: SearchIntent, lat: float, lon: float) -> dict:
    if not intent.category and not any(map(_safe, intent.keywords or [intent.raw])):
        raise PlacesError("Tell me what you are looking for, e.g. “pharmacies near me”.")

    if localdata.covers(lat, lon):
        return await asyncio.to_thread(search_local, intent, lat, lon)

    steps = plan(intent, lat, lon)
    places: list[dict] = []
    host = ""
    cached = True
    radius = intent.radius_m
    for step in steps:
        radius = step["radius"]
        key = f"{round(lat, 4)}:{round(lon, 4)}:{radius}:{step['query']}"
        hit = _cache.get(key)
        if hit is None:
            cached = False
            try:
                hit = await _fetch(client, intent, step["query"], lat, lon, radius)
            except PlacesError as exc:
                raise PlacesUnavailable(str(exc), steps) from exc
            _cache.set(key, hit)
        elements, host = hit
        places = collect(elements, lat, lon, intent.category)
        if len(places) >= MIN_RESULTS:
            break

    backup = "backup" in host
    source = f"OpenStreetMap via {'Photon' if backup else 'Overpass'} ({host})" + (" · cached" if cached else "")
    return finish(intent, places, radius, source, [BACKUP_NOTICE] if backup else [])
