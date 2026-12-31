"""The LLM is untrusted input: its JSON must be validated before it reaches Overpass."""

import json

import httpx
import pytest

from app import intent as intent_mod
from app.intent import intent_from_llm, parse
from app.places import build_query


def test_valid_llm_output_becomes_intent():
    i = intent_from_llm("pharmcy open all nite in banjra hils", {
        "category": "pharmacy", "osm_tags": [], "keywords": [], "place": "Banjara Hills",
        "radius_km": None, "only_24_7": True, "label": "24/7 pharmacies"})
    assert (i.category, i.place, i.only_24_7, i.parser) == ("pharmacy", "Banjara Hills", True, "llm")


def test_bad_llm_values_are_dropped():
    i = intent_from_llm("x", {
        "category": "casino", "keywords": ["Mattress!", "near", "mattress"],
        "osm_tags": [{"key": "shop", "value": "bed\"];out;"}, {"key": "shop", "value": "bed"},
                     {"key": "name", "value": "x"}],
        "place": "near me", "radius_km": 500, "only_24_7": False, "label": "Mattress shops"})
    assert i.category is None
    assert i.osm_tags == [("shop", "bed")]          # injection attempt and unknown key removed
    assert i.keywords == ["mattress"]               # cleaned, filler and duplicates removed
    assert i.place is None and i.radius_m == 15000  # "near me" is not a place; radius clamped
    assert i.label == "Mattress shops"


def test_osm_tags_drive_the_overpass_query():
    i = intent_from_llm("mattress", {"category": None, "osm_tags": [{"key": "shop", "value": "bed"}],
                                     "keywords": ["mattress"], "place": None, "radius_km": None,
                                     "only_24_7": False, "label": "Mattress shops"})
    q = build_query(i, 17.4, 78.4, 2000)
    assert 'nwr["shop"="bed"]' in q and 'nwr["name"~"mattress",i]' in q


@pytest.fixture
def llm(monkeypatch):
    intent_mod._llm_cache.clear()
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    calls = []

    def respond(payload):
        def handler(request: httpx.Request):
            calls.append(json.loads(request.content))
            if payload is None:
                return httpx.Response(500)
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}]})
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return respond, calls


async def test_llm_is_used_first_and_cached(llm):
    respond, calls = llm
    client = respond({"category": "dentist", "osm_tags": [], "keywords": [], "place": None,
                      "radius_km": None, "only_24_7": False, "label": "Dentists"})
    i = await parse("my tooth is paining", client)
    assert i.category == "dentist" and i.parser == "llm"
    await parse("My tooth  is paining", client)       # same request, different spacing/case
    assert len(calls) == 1
    sent = calls[0]
    assert sent["temperature"] == 0 and sent["response_format"]["json_schema"]["strict"] is True
    assert sum(m["role"] == "assistant" for m in sent["messages"]) == len(intent_mod.FEW_SHOT)


async def test_llm_failure_falls_back_to_rules(llm):
    respond, _ = llm
    i = await parse("pharmacies near me", respond(None))
    assert i.category == "pharmacy" and i.parser == "rules"


async def test_no_key_means_rules_only(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    i = await parse("atm", httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    assert i.parser == "rules" and i.category == "atm"
