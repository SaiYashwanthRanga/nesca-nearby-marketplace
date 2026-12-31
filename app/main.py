"""Nearby marketplace API + static web app.

Run:  uvicorn app.main:app --reload --port 8001
"""

from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import (
    env,  # noqa: F401  (must load .env before the modules below read it)
    geo,
    places,
)
from . import intent as intent_mod
from .intent import CATEGORIES

STATIC = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # One pooled client for every outbound call (keeps connections warm).
    app.state.http = httpx.AsyncClient(follow_redirects=True)
    yield
    await app.state.http.aclose()


app = FastAPI(title="Nearby Marketplace", lifespan=lifespan)


def error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


@app.get("/api/categories")
async def categories():
    return [{"key": k, "label": v[0]} for k, v in CATEGORIES.items()]


@app.get("/api/geocode")
async def geocode(q: str = Query(..., min_length=2, max_length=120),
                  lat: float | None = None, lon: float | None = None):
    try:
        return await geo.geocode(app.state.http, q, (lat, lon) if lat is not None and lon is not None else None)
    except geo.GeoUnavailable as exc:
        # The browser can ask Nominatim itself (its IP is not a rate-limited cloud address).
        return JSONResponse({"error": str(exc), "client_fallback": {"geocode": q}}, status_code=503)
    except geo.GeoError as exc:
        return error(404, str(exc))


@app.get("/api/reverse")
async def reverse(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    return {"label": await geo.reverse(app.state.http, lat, lon)}


@app.get("/api/search")
async def search(q: str = Query(..., min_length=1, max_length=160),
                 lat: float | None = Query(None, ge=-90, le=90),
                 lon: float | None = Query(None, ge=-180, le=180),
                 category: str | None = None,
                 resolved_place: str | None = Query(None, max_length=200)):
    client = app.state.http
    parsed = await intent_mod.parse(q, client)
    if category in CATEGORIES:          # a chip was tapped: trust it over the text
        parsed.category = category

    center = None
    if parsed.place and resolved_place and lat is not None and lon is not None:
        center = {"lat": lat, "lon": lon, "label": resolved_place}   # the browser already geocoded the place
    elif parsed.place:                  # "pharmacies in Banjara Hills" overrides the current location
        try:
            center = await geo.geocode(client, parsed.place, (lat, lon) if lat is not None and lon is not None else None)
        except geo.GeoUnavailable as exc:
            return JSONResponse({"error": str(exc), "client_fallback": {"geocode": parsed.place}}, status_code=503)
        except geo.GeoError as exc:
            if lat is None or lon is None:
                return error(404, str(exc))
            parsed.place = None         # unknown place name: search around the user instead
    if center is None:
        if lat is None or lon is None:
            return error(400, "Set your location first: tap “Use my location” or type an area.")
        center = {"lat": lat, "lon": lon, "label": None}

    try:
        result = await places.search(client, parsed, center["lat"], center["lon"])
    except places.PlacesUnavailable as exc:
        # Our server's IP is being refused. Hand the browser the exact queries to run itself;
        # it posts the raw results back to /api/search/process for the same normalising and filtering.
        return JSONResponse({"error": str(exc), "intent": parsed.to_dict(), "center": center,
                             "client_fallback": {"steps": exc.steps, "mirrors": places.PUBLIC_MIRRORS}}, status_code=503)
    except places.PlacesError as exc:
        return error(503, str(exc))
    return {"intent": parsed.to_dict(), "center": center, **result}


class ClientResults(BaseModel):
    q: str = Field(min_length=1, max_length=160)
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    radius: int
    category: str | None = None
    center_label: str | None = Field(None, max_length=200)
    source: str = Field("browser", max_length=80)
    elements: list[dict] = Field(default_factory=list, max_length=3000)


@app.post("/api/search/process")
async def process_client_results(body: ClientResults):
    """Second half of the browser fallback: same pipeline as /api/search, on elements the browser fetched."""
    parsed = await intent_mod.parse(body.q, app.state.http)
    if body.category in CATEGORIES:
        parsed.category = body.category
    if body.radius not in {s["radius"] for s in places.plan(parsed, body.lat, body.lon)}:
        return error(400, "Unexpected search radius.")
    found = places.collect(body.elements, body.lat, body.lon, parsed.category)
    host = body.source.replace("https://", "").split("/")[0]
    result = places.finish(parsed, found, body.radius, f"OpenStreetMap via Overpass ({host}, fetched by your browser)", [])
    center = {"lat": body.lat, "lon": body.lon, "label": body.center_label}
    return {"intent": parsed.to_dict(), "center": center, "enough": len(found) >= places.MIN_RESULTS, **result}


@app.get("/api/health")
async def health():
    return {"ok": True, "llm_configured": intent_mod.llm_enabled()}


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
