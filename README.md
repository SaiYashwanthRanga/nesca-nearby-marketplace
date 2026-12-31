# Nearby: live nearby marketplace (NESCA Round 1, Scenario 1)

[![CI](https://github.com/SaiYashwanthRanga/nesca-nearby-marketplace/actions/workflows/ci.yml/badge.svg)](https://github.com/SaiYashwanthRanga/nesca-nearby-marketplace/actions/workflows/ci.yml)

**Live demo:** https://nesca-nearby-marketplace.onrender.com (free hosting: the first load after a quiet spell takes 30–60 s to wake up)

Find nearby businesses and services from a plain-language request such as
"pharmacies near me", "24 hour pharmacy in Banjara Hills" or "biryani within 3 km".
Results are **live OpenStreetMap data**, not sample listings, and refresh whenever the
location or the request changes.

## Run it (about 2 minutes)

Requires Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8001
```

Open http://localhost:8001. **No API keys are needed.** `cp .env.example .env` is optional
(it holds a contact for the geocoder and an optional OpenAI key).

Tests (offline, with mocked network): `pip install -r requirements-dev.txt && pytest`


## AI layer (optional, `OPENAI_API_KEY`)

With a key set, `app/intent.py` asks gpt-4o-mini to parse the request **first**; the rules
parser is the free fallback when there is no key or the call fails.

- **Prompt:** generated category catalogue, 8 explicit rules (needs from symptoms, Indian English,
  typo-corrected place names, OSM tags for places outside the categories), 4 few-shot examples.
- **Determinism:** strict JSON schema, temperature 0, answers cached per normalised query.
- **Safety:** model output is untrusted. Categories must be in the enum, OSM tags must match
  `^[a-z_]{2,30}$` with an allowed key, keywords are cleaned, radius is clamped, "near me" is not a place.
  `tests/test_llm_intent.py` includes an injection attempt.

## User journey

1. **Location**: tap *Use my location* (browser GPS), or type an area ("Madhapur, Hyderabad").
   A request can also carry its own place: "ATM near Charminar".
2. **Search**: type a request, or tap a category chip.
3. **Live results**: a list sorted by distance with address, phone, opening hours, website,
   directions and the source record, plus pins on a map.
4. **Dynamic updates**: typing (debounced 600 ms), changing location, tapping a chip or
   panning the map and pressing *Search this area* all re-run the search. Outdated requests
   are cancelled so results never flicker back to an old query. The URL keeps the state,
   so a search can be shared or bookmarked.

## How it works

```
browser (static/app.js, Leaflet)
   │  /api/search?q=…&lat=…&lon=…
   ▼
FastAPI (app/main.py)
   ├─ intent.py   plain language → {category, keywords, place, radius, 24/7}
   │              rules first; optional gpt-4o-mini (JSON-schema output) for requests the rules miss
   ├─ geo.py      Nominatim geocoding: throttled to 1 req/s, cached 24 h
   └─ places.py   Overpass API query → normalise → dedupe → sort by distance
                  3 mirrors with failover, 10-min cache, auto-widen 2 → 5 → 10 km
```

### Key decisions

| Decision | Why | Trade-off |
|---|---|---|
| **OpenStreetMap (Overpass + Nominatim)** instead of Google Places | Free, no billing account or key, real data, licence (ODbL) permits this use with attribution | Thinner coverage than Google for small shops; few ratings or photos; hours often missing |
| Backend proxy, not browser → API | One place for caching, rate limiting, failover and (future) keys; the browser never sees secrets | One more hop |
| Rules-based intent parser first, LLM optional | Instant, free, predictable, testable; the LLM can only pick from the same category list, so it cannot invent a search the backend cannot run | Rules need a vocabulary; unusual phrasing falls back to name search |
| Auto-widen radius when there are fewer than 5 results | Sparse areas still get useful answers | More Overpass calls in sparse areas (cached) |
| Soft filters ("24/7", "biryani") with a visible notice when nothing matches | Never shows an empty screen because of missing OSM tags | User has to read the notice |

### Handling limits and failures

- **Overpass busy or rate-limited (429/504)**: fails over to the next mirror, then to
  **Photon** (an independent OSM search) behind a 60-second circuit breaker.
- **Server's own IP blocked** (found in deployment: the free OSM servers refuse Render's shared
  cloud IPs, including Nominatim): the API replies `503` with the exact Overpass queries to run.
  The **browser** fetches them from the visitor's own connection and posts the raw results to
  `POST /api/search/process`, which runs the same normalise, filter and sort pipeline. Geocoding
  falls back to Nominatim from the browser in the same way. The logic stays on the server, and
  only the network hop moves.
- **Nominatim policy** (1 req/s, identify yourself, cache): enforced with an async lock,
  a User-Agent and a 24 h cache.
- **Location permission denied**: explains why and focuses the manual location box.
- **Unknown place name**: a friendly message, then falls back to searching around the user.
- **Untrusted data**: OSM is crowd-edited, so all text is rendered with `textContent` and
  website links are forced to `http(s)`.

## Limitations and next steps

- Overpass public servers are shared, so for production: self-hosted Overpass or a paid
  Places API behind the same `places.search()` interface, plus Redis instead of the in-memory cache.
- "Open now" is not evaluated. OSM `opening_hours` is shown raw (a parser like
  `opening_hours.js` would fix this).
- No ranking beyond distance. Next: relevance, ratings and business-claimed listings.

Map data © OpenStreetMap contributors.
