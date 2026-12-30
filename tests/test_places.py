import httpx
import pytest

from app import places
from app.intent import parse_rules

LAT, LON = 17.4126, 78.4482


def element(i, name, lat=17.413, lon=78.449, **tags):
    return {"type": "node", "id": i, "lat": lat, "lon": lon, "tags": {"amenity": "pharmacy", "name": name, **tags}}


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.fixture(autouse=True)
def clear_cache():
    places._cache._store.clear()


def test_query_uses_category_tags():
    q = places.build_query(parse_rules("pharmacies near me"), LAT, LON, 2000)
    assert '"amenity"~"^(pharmacy)$"' in q and '"shop"~"^(chemist)$"' in q
    assert "(around:2000,17.412600,78.448200)" in q


def test_keyword_is_sanitised():
    i = parse_rules('apollo"];out;')
    q = places.build_query(i, LAT, LON, 2000)
    assert '"];out;' not in q.split("(around")[0].split("nwr")[1]


async def test_falls_over_to_next_mirror_and_sorts_by_distance():
    calls = []

    def handler(req):
        calls.append(req.url.host)
        if len(calls) == 1:
            return httpx.Response(429, text="Too many requests")
        return httpx.Response(200, json={"elements": [
            element(1, "Far", lat=17.43), element(2, "Near"), element(3, "Mid", lat=17.42),
            element(4, "Near"),  # duplicate of #2 -> deduped
            element(5, "Also", lat=17.44), element(6, "More", lat=17.45),
        ]})

    async with mock_client(handler) as c:
        r = await places.search(c, parse_rules("pharmacy"), LAT, LON)
    assert calls[0] != calls[1]
    assert [p["name"] for p in r["places"]][:3] == ["Near", "Mid", "Far"]
    assert len(r["places"]) == 5


async def test_widens_radius_when_few_results():
    radii = []

    def handler(req):
        body = req.content.decode()
        radii.append(int(body.split("around%3A")[1].split("%2C")[0]))
        n = 1 if radii[-1] == 2000 else 6
        return httpx.Response(200, json={"elements": [element(i, f"P{i}", lat=17.413 + i / 1000) for i in range(n)]})

    async with mock_client(handler) as c:
        r = await places.search(c, parse_rules("pharmacy"), LAT, LON)
    assert radii == [2000, 5000]
    assert r["radius_m"] == 5000 and r["notices"]


async def test_all_mirrors_down_raises_friendly_error():
    async with mock_client(lambda req: httpx.Response(504)) as c:
        with pytest.raises(places.PlacesError, match="busy"):
            await places.search(c, parse_rules("pharmacy 1 km"), LAT, LON)


async def test_24_7_filter_falls_back_with_notice():
    els = [element(i, f"P{i}", lat=17.413 + i / 1000) for i in range(6)]
    async with mock_client(lambda req: httpx.Response(200, json={"elements": els})) as c:
        r = await places.search(c, parse_rules("24 hour pharmacy"), LAT, LON)
    assert len(r["places"]) == 6 and "24/7" in r["notices"][0]
