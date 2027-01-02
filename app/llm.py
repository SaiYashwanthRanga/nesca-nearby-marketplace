"""The only door to the paid LLM. Every call passes the same four cost controls:

1. permanent answer cache (SQLite): the same question is never paid for twice, by anyone
2. daily budget: when it is spent, the app carries on with the free parser
3. per-visitor hourly limit: one person (or bot) cannot use up everyone's budget
4. short outputs (max_tokens) on the cheapest suitable model

Costs are measured from the token counts the API returns and shown at /api/usage.
"""

import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path

import httpx

URL = "https://api.openai.com/v1/chat/completions"
# USD per million tokens. Defaults are gpt-4o-mini; override when OPENAI_MODEL changes.
PRICE_IN = float(os.getenv("LLM_PRICE_INPUT", "0.15"))
PRICE_CACHED = float(os.getenv("LLM_PRICE_CACHED_INPUT", "0.075"))
PRICE_OUT = float(os.getenv("LLM_PRICE_OUTPUT", "0.60"))
DAILY_BUDGET = float(os.getenv("LLM_DAILY_BUDGET_USD", "0.10"))
PER_VISITOR_HOUR = int(os.getenv("LLM_CALLS_PER_VISITOR_HOUR", "30"))
RESERVE = 0.001         # assumed cost of a call still in flight, so parallel calls cannot overshoot
STATE = os.getenv("STATE_DB", str(Path(__file__).resolve().parent.parent / "data" / "state.db"))

answered: Counter = Counter()       # how requests were answered since start: rules / cache / llm
_visitors: dict[str, deque] = defaultdict(deque)
_in_flight = 0
_db: sqlite3.Connection | None = None


def db() -> sqlite3.Connection:
    global _db
    if _db is None:
        try:
            Path(STATE).parent.mkdir(parents=True, exist_ok=True)
            _db = sqlite3.connect(STATE, check_same_thread=False, isolation_level=None)
            _db.execute("create table if not exists answers(k text primary key, v text, at real)")
        except sqlite3.Error:       # read-only disk: keep working from memory
            _db = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
            _db.execute("create table if not exists answers(k text primary key, v text, at real)")
        _db.execute("create table if not exists spend(day text primary key, usd real, calls int)")
    return _db


def enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


def normalise(text: str) -> str:
    """"Pharmacy, near me?" and "pharmacy near me" share one cache entry."""
    return " ".join(re.sub(r"[?!.,;:\"“”]+", " ", text.lower()).split())


def cached(key: str) -> dict | None:
    row = db().execute("select v from answers where k=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def spent_today() -> tuple[float, int]:
    return db().execute("select usd, calls from spend where day=?", (_today(),)).fetchone() or (0.0, 0)


def _allowed(visitor: str) -> bool:
    if spent_today()[0] + (_in_flight + 1) * RESERVE > DAILY_BUDGET:
        return False
    if len(_visitors) > 5000:
        _visitors.clear()
    calls, now = _visitors[visitor], time.monotonic()
    while calls and now - calls[0] > 3600:
        calls.popleft()
    if len(calls) >= PER_VISITOR_HOUR:
        return False
    calls.append(now)
    return True


async def ask(client: httpx.AsyncClient, key: str, messages: list[dict], schema: dict, *,
              visitor: str = "local", max_tokens: int = 220, timeout: float = 8) -> tuple[dict | None, str]:
    """Returns (answer, "cache" | "llm" | "off"). The answer is None on any refusal or failure."""
    global _in_flight
    if not enabled():
        return None, "off"
    if (hit := cached(key)) is not None:
        return hit, "cache"
    if not _allowed(visitor):
        return None, "off"
    _in_flight += 1
    try:
        resp = await client.post(
            URL, headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"}, timeout=timeout,
            json={"model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"), "temperature": 0, "max_tokens": max_tokens,
                  "response_format": {"type": "json_schema", "json_schema": schema}, "messages": messages})
        resp.raise_for_status()
        body = resp.json()
        _charge(body.get("usage") or {})            # charge first: a malformed answer was still paid for
        data = json.loads(body["choices"][0]["message"]["content"])
        if not isinstance(data, dict):
            return None, "off"
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return None, "off"
    finally:
        _in_flight -= 1
    db().execute("insert or replace into answers values(?,?,?)", (key, json.dumps(data), time.time()))
    return data, "llm"


def _charge(usage: dict) -> None:
    prompt, out = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
    hit = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    usd = ((prompt - hit) * PRICE_IN + hit * PRICE_CACHED + out * PRICE_OUT) / 1e6
    db().execute("insert into spend values(?,?,1) on conflict(day) do update set usd=usd+excluded.usd, calls=calls+1",
                 (_today(), usd))


def usage() -> dict:
    usd, calls = spent_today()
    total = sum(answered.values())
    return {
        "today_usd": round(usd, 6), "daily_budget_usd": DAILY_BUDGET, "llm_calls_today": calls,
        "avg_call_usd": round(usd / calls, 6) if calls else None,
        "searches_since_start": total, "answered_by": dict(answered),
        "free_share": round(1 - answered["llm"] / total, 3) if total else None,
    }
