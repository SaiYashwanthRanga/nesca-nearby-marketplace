# Nearby: live nearby marketplace (NESCA Round 1, Scenario 1)

[![CI](https://github.com/SaiYashwanthRanga/nesca-nearby-marketplace/actions/workflows/ci.yml/badge.svg)](https://github.com/SaiYashwanthRanga/nesca-nearby-marketplace/actions/workflows/ci.yml)

**Live demo:** https://nesca-nearby-marketplace.onrender.com (free hosting: the first load after a quiet spell takes 30–60 s to wake up)

Say what you need the way you would say it to a friend, and find it close by:
"pharmacy and atm", "my tooth is paining", "दवाई की दुकान", "biryani within 3 km".

Searches run on the app's **own index of about 712,000 real places** in seven metros (Hyderabad, Bengaluru, Mumbai,
Delhi NCR, Chennai, Pune, Kolkata), so there is no map server to be busy. Other areas use live OpenStreetMap data.

## Run it (about 2 minutes)

Requires Python 3.10+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --port 8001
```

Open http://localhost:8001. The first start unpacks the place index, which takes a few seconds.
**No API key is needed**; for the AI features, `cp .env.example .env` and add an `OPENAI_API_KEY`.

Tests (offline, no key): `pip install -r requirements-dev.txt && pytest`

## What people can do

- **Say it their way**: everyday situations to tap, typing, or speech in seven Indian languages (where the browser supports it).
- **Several needs at once**: "pharmacy and atm" searches one and offers the other.
- **Emergencies**: "chest pain" shows 112 and 108 at once and lists hospitals, not skin clinics. Rules only, never an LLM.
- **Help me choose**: an AI shortlist with reasons checked against the data.
- **Type-ahead** with real place names, filters (open now, has phone, nearest), saved places, sharing, directions, one-tap calls.

## How it works

```
request ─► intent.py   1. rules (free, instant)   2. cached answer (free)   3. gpt-4o-mini, validated
        ─► localdata.py  SQLite + FTS5 index, offline geocoder          (inside the seven metros)
           places.py     live Overpass, then Photon, then the browser   (everywhere else)
        ─► ranking: distance, listing confidence, phone, open now
"Help me choose" ─► assist.py   retrieve top 12 ─► LLM picks numbers + reasons from a list ─► server verifies
```

### Keeping the LLM cheap (`app/llm.py`)

Every paid call goes through one function with these controls:

| Control | Effect |
|---|---|
| Free parser first | The LLM is asked only when words are left unexplained (situations, other languages, unusual phrasing) |
| No search while typing | Suggestions come from the local index; half-typed words cost nothing |
| Permanent answer cache | The same question is never paid for twice, whoever asks |
| Daily budget (`LLM_DAILY_BUDGET_USD`, default $0.10) and hourly limit per visitor | When reached, the app continues on the free parser |
| Small outputs, small model | A call costs about $0.0002, measured from returned token counts |

`/api/usage` shows today's spend and how searches were answered.

### Key decisions

| Decision | Why | Trade-off |
|---|---|---|
| **Ship an index (Overture Maps)** instead of calling public Overpass | Public servers refuse cloud hosts and are often overloaded; a local query takes milliseconds | Data is a snapshot (December 2026); rebuild with `scripts/build_data.py` |
| **SQLite, not PostgreSQL** | Read-only data that fits in one file; FTS5 covers name search; nothing to host | Move to PostGIS once users write data (reviews, business claims) |
| **RAG for recommendations only** | The model sees only retrieved places and can only return their numbers | No ratings or reviews in open data, so it cannot judge quality |
| **No vector search** | 28 categories, a typo fixer and full-text search cover the clear requests; the cached LLM covers the rest | Revisit if the index gains descriptions or reviews |
| Fixed list of AI reasons | With free text the model claimed "a comfortable setting" that no data supported | Plainer sentences |

### Safety

LLM output is untrusted: categories must exist, tags match a strict pattern, radius is clamped, unknown picks are dropped.
User text is quoted in full-text queries and sanitised for Overpass. All place data is rendered with `textContent`.
With a key set, unclear requests and the shortlist's place details are sent to OpenAI; coordinates are not.

## Limitations

- **Opening hours are known for only about 1% of places.** The app shows them when known and otherwise says to call.
- Some open listings are outdated or misfiled. The build drops low-confidence and contradictory ones, not all of them.
- Outside the seven metros, results depend on the free public servers.
- On free hosting the answer cache and the spend counter reset when the service restarts. Also set a limit in the OpenAI account.

Data: Overture Maps Foundation places and divisions (release 2026-12-16; CDLA-Permissive 2.0 and ODbL sources),
© OpenStreetMap contributors (ODbL).
