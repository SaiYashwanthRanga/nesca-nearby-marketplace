"""The app must stay useful while spending as little as possible on the LLM."""

import pytest

from app import llm
from app.intent import parse

from .conftest import HYD

DENTIST = {"category": "dentist", "osm_tags": [], "keywords": [], "place": None, "radius_km": None,
           "only_24_7": False, "open_now": False, "also": [], "label": "Dentists"}


@pytest.mark.parametrize("q", ["pharmacies near me", "pharmcy open now", "atm in Banjara Hills", "apollo pharmacy", "ikea",
                               "mattress shop", "Medical Hall 3", "City Care Hospital", "pharmacy and atm", "chest pain", "hello"])
async def test_clear_requests_never_reach_the_llm(q, index, openai):
    respond, calls = openai
    await parse(q, respond(DENTIST), *HYD)
    assert calls == []


@pytest.mark.parametrize("q", ["my tooth is paining badly", "दवाई की दुकान", "what is AI"])
async def test_unclear_requests_do(q, index, openai):
    respond, calls = openai
    await parse(q, respond(DENTIST), *HYD)
    assert len(calls) == 1


async def test_cost_is_measured_from_real_token_counts(openai):
    respond, _ = openai
    await parse("my tooth is paining", respond(DENTIST, tokens=(1000, 100)))
    usd, calls = llm.spent_today()
    assert calls == 1 and usd == pytest.approx((1000 * 0.15 + 100 * 0.60) / 1e6)


async def test_daily_budget_stops_paid_calls_but_not_the_app(openai, monkeypatch):
    respond, calls = openai
    monkeypatch.setattr(llm, "DAILY_BUDGET", 0.0)
    i = await parse("dentist who is gentle", respond(DENTIST))
    assert calls == [] and i.category == "dentist" and i.parser == "rules"


async def test_one_visitor_cannot_spend_everything(openai, monkeypatch):
    respond, calls = openai
    monkeypatch.setattr(llm, "PER_VISITOR_HOUR", 2)
    for n in range(4):
        await parse(f"tooth trouble number{n}", respond(DENTIST), visitor="a")
    assert len(calls) == 2
    await parse("tooth trouble again", respond(DENTIST), visitor="b")
    assert len(calls) == 3
