from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app import assist, hours, localdata, main, places
from app.intent import parse_rules

from .conftest import HYD


def offline():
    def refuse(request):
        raise AssertionError(f"unexpected network call to {request.url.host}")
    return httpx.AsyncClient(transport=httpx.MockTransport(refuse))


async def test_search_inside_a_metro_uses_no_network(index):
    r = await places.search(offline(), parse_rules("pharmacy"), *HYD)
    assert r["places"][0]["name"] == "Apollo Pharmacy" and len(r["places"]) == 7


async def test_medical_emergency_shows_real_hospitals_only(index):
    i = parse_rules("severe chest pain")
    r = await places.search(offline(), i, *HYD)
    assert i.emergency == "medical" and [p["name"] for p in r["places"]] == ["City Care Hospital"]


async def test_beauty_clinics_do_not_outrank_hospitals(index):
    r = await places.search(offline(), parse_rules("hospital"), *HYD)
    assert r["places"][0]["name"] == "City Care Hospital"


async def test_brand_widens_until_found(index):
    r = await places.search(offline(), parse_rules("ikea"), *HYD)
    assert [p["name"] for p in r["places"]] == ["IKEA"] and r["radius_m"] == 10000


@pytest.mark.parametrize("text,lat", [("Banjara Hills", 17.41774), ("banjra hills", 17.41774), ("Koramangala, Bangalore", 12.93574),
                                      ("koramangala bangalore", 12.93574), ("Warangal", 17.98206), ("Hyderabad", 17.385)])
def test_offline_geocoder(index, text, lat):
    assert localdata.geocode(text, HYD)["lat"] == lat


def test_unknown_place_and_hostile_text(index):
    assert localdata.geocode("zzzz qqqq", HYD) is None
    assert localdata.suggest('" OR name:*', *HYD) == []
    assert localdata.find(None, ['") OR ("'], *HYD, 2000) == []


@pytest.mark.parametrize("text,when,expected", [
    ("24/7", "2027-01-04 03:00", "Open 24 hours"),
    ("Mo-Sa 09:00-21:00; Su off", "2027-01-04 20:00", "Open until 9 pm"),
    ("Mo-Sa 09:00-21:00; Su off", "2027-01-03 20:00", "Closed now"),
    ("Mo-Su 10:00-14:00,17:30-23:30", "2027-01-04 15:00", "Closed · opens 5:30 pm"),
    ("Fr-Sa 18:00-02:00", "2027-01-03 01:00", "Open until 2 am"),        # Saturday night's shift, early Sunday
    ("sunrise-sunset", "2027-01-04 12:00", None), (None, "2027-01-04 12:00", None)])
def test_opening_hours(text, when, expected):
    got = hours.status(text, datetime.fromisoformat(when))
    assert (got and got["text"]) == expected


async def test_ai_picks_cannot_invent_places(openai):
    respond, _ = openai
    found = [{"id": f"p{i}", "name": f"P{i}", "kind": "cafe", "distance_m": i, "address": "", "phone": None, "website": None}
             for i in range(3)]
    client = respond({"picks": [{"n": 99, "reasons": ["close"]}, {"n": 2, "reasons": ["open_now", "can_call", "close", "great food"]},
                                {"n": 2, "reasons": []}], "tip": ""})
    best = await assist.pick(client, "coffee", found, "v")
    # place 99 does not exist; "open" and "phone" are not in the data; "great food" is not a known reason
    assert [(p["id"], p["why"]) for p in best["picks"]] == [("p1", "1 m away.")]


def test_api_end_to_end(index):
    with TestClient(main.app) as c:
        at = {"lat": HYD[0], "lon": HYD[1]}
        d = c.get("/api/search", params={"q": "pharmacy and atm", **at}).json()
        assert d["intent"]["also"] == [{"key": "atm", "label": "ATMs"}] and d["places"]
        assert c.get("/api/search", params={"q": "hello", **at}).status_code == 422
        assert c.get("/api/picks", params={"q": "pharmacy", **at}).status_code == 503      # no key: refuses politely
        assert c.get("/api/suggest", params={"q": "medp", **at}).json()["places"][0]["name"] == "MedPlus"
        assert c.get("/api/usage").json()["llm_calls_today"] == 0
