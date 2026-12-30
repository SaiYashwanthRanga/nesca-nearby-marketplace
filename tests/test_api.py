import pytest
from fastapi.testclient import TestClient

from app import geo, main, places

ELEMENTS = [{"type": "node", "id": i, "lat": 17.413 + i / 1000, "lon": 78.449,
             "tags": {"amenity": "pharmacy", "name": f"P{i}"}} for i in range(6)]


@pytest.fixture
def client():
    places._cache._store.clear()
    places._overpass_down_until = 0.0
    with TestClient(main.app) as c:
        yield c


def test_blocked_server_hands_the_browser_a_plan(client, monkeypatch):
    async def down(*a, **k):
        raise places.PlacesError("busy")
    monkeypatch.setattr(places, "_fetch", down)
    r = client.get("/api/search", params={"q": "pharmacy", "lat": 17.41, "lon": 78.44})
    assert r.status_code == 503
    fb = r.json()["client_fallback"]
    assert [s["radius"] for s in fb["steps"]] == [2000, 5000, 10000]
    assert "around:2000" in fb["steps"][0]["query"] and fb["mirrors"] == places.PUBLIC_MIRRORS


def test_process_runs_the_same_pipeline(client):
    body = {"q": "pharmacy", "lat": 17.4126, "lon": 78.4482, "radius": 2000,
            "source": "https://overpass.kumi.systems/api/interpreter", "elements": ELEMENTS + [{"junk": True}]}
    d = client.post("/api/search/process", json=body).json()
    assert d["enough"] and len(d["places"]) == 6
    assert d["places"][0]["name"] == "P0" and "fetched by your browser" in d["source"]


def test_process_rejects_unplanned_radius(client):
    body = {"q": "pharmacy", "lat": 17.4, "lon": 78.4, "radius": 999, "elements": []}
    assert client.post("/api/search/process", json=body).status_code == 400


def test_geocoder_outage_asks_browser_to_geocode(client, monkeypatch):
    async def down(*a, **k):
        raise geo.GeoUnavailable("refused")
    monkeypatch.setattr(geo, "geocode", down)
    r = client.get("/api/search", params={"q": "pharmacy in Banjara Hills", "lat": 17.4, "lon": 78.4})
    assert r.status_code == 503 and r.json()["client_fallback"] == {"geocode": "Banjara Hills"}
    # second call: browser resolved it, so the server must not geocode again
    async def ok(*a, **k):
        return [], "test"
    monkeypatch.setattr(places, "_fetch", ok)
    r = client.get("/api/search", params={"q": "pharmacy in Banjara Hills", "lat": 17.41, "lon": 78.44,
                                          "resolved_place": "Banjara Hills, Hyderabad"})
    assert r.status_code == 200 and r.json()["center"]["label"] == "Banjara Hills, Hyderabad"


