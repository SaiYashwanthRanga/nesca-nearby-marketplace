import json
import sqlite3

import httpx
import pytest

from app import llm, localdata

HYD = (17.4126, 78.4392)


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """Tests never call OpenAI, never touch the real place index, and never share cached answers."""
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr(localdata, "_ready", False)
    monkeypatch.setattr(localdata, "DB", tmp_path / "none.db")
    monkeypatch.setattr(localdata, "PACKED", tmp_path / "none.xz")
    monkeypatch.setattr(llm, "STATE", str(tmp_path / "state.db"))
    monkeypatch.setattr(llm, "_db", None)
    llm.answered.clear()
    llm._visitors.clear()


@pytest.fixture
def index(monkeypatch, tmp_path):
    """A tiny Hyderabad with the same schema as the real index."""
    path = tmp_path / "places.db"
    con = sqlite3.connect(path)
    con.executescript("""create table places(id integer primary key,name,cat,app,lat int,lon int,conf int,phone,web,addr,hours,src);
        create table areas(name,kind,lat int,lon int,region,pop int); create table metros(name,w,e,s,n);
        insert into metros values('hyderabad',78.2,78.7,17.2,17.65);""")
    places = [("Apollo Pharmacy", "pharmacy", "pharmacy", 100, 90, "+9140111", "24/7"),
              ("MedPlus", "pharmacy", "pharmacy", 200, 90, "+9140222", "Mo-Su 09:00-21:00"),
              *[(f"Medical Hall {i}", "pharmacy", "pharmacy", 300 + i * 50, 60, None, None) for i in range(5)],
              ("Glow Hair Transplant", "hospital", "hospital", 50, 95, "+91401", None),
              ("City Care Hospital", "hospital", "hospital", 900, 90, "+91402", None),
              ("SBI ATM", "atm", "atm", 120, 80, None, None),
              ("IKEA", "furniture_store", None, 7000, 99, None, None),
              ("Sleepwell Mattress", "mattress_store", None, 400, 90, None, None),
              ("Hello Curry", "indian_restaurant", "restaurant", 500, 90, None, None)]
    con.executemany("insert into places(name,cat,app,lat,lon,conf,phone,hours,src) values(?,?,?,?,?,?,?,?,'overture')",
                    [(n, c, a, round((HYD[0] + m / 111_000) * 1e5), round(HYD[1] * 1e5), cf, ph, h)
                     for n, c, a, m, cf, ph, h in places])
    con.executemany("insert into areas values(?,?,?,?,?,?)", [
        ("Banjara Hills", "area", 1741774, 7843990, "TS", None), ("Koramangala", "area", 1293574, 7762408, "KA", None),
        ("Warangal", "city", 1798206, 7959710, "TS", 811844), ("Banjara Hills", "village", 2000000, 8000000, "XX", None)])
    con.commit()
    con.close()
    localdata.index(path)
    monkeypatch.setattr(localdata, "DB", path)
    monkeypatch.setattr(localdata, "_ready", True)


@pytest.fixture
def openai(monkeypatch):
    """A fake OpenAI. Returns (client_factory, recorded_requests)."""
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    calls = []

    def respond(payload, tokens=(1000, 100)):
        def handler(request: httpx.Request):
            calls.append(json.loads(request.content))
            if payload is None:
                return httpx.Response(500)
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}],
                                             "usage": {"prompt_tokens": tokens[0], "completion_tokens": tokens[1]}})
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return respond, calls
