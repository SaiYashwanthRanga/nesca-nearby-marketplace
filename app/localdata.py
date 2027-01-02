"""The app's own place index: Overture Maps + OpenStreetMap hours, in one SQLite file.

Why: the free live map servers refuse cloud hosts and are often overloaded. Shipping the data means
a search is a ~10 ms local query that cannot be rate-limited. SQLite (not PostgreSQL) because the data
is read-only, fits in one file and needs no server; its built-in FTS5 covers the name search.

`data/places.db.xz` is committed. `python -m app.localdata` unpacks and indexes it (Render does this at
build time; otherwise it happens on first start). Rebuild the data with scripts/build_data.py.
"""

import difflib
import lzma
import math
import os
import re
import shutil
import sqlite3
import threading
from pathlib import Path
from urllib.parse import quote_plus

from .distance import haversine_m

DATA = Path(__file__).resolve().parent.parent / "data"
PACKED = DATA / "places.db.xz"
DB = Path(os.getenv("PLACES_DB", str(DATA / "places.db")))

CITY_ALIASES = {"bangalore": "bengaluru", "bombay": "mumbai", "calcutta": "kolkata", "madras": "chennai",
                "gurgaon": "gurugram", "new delhi": "delhi", "hyd": "hyderabad", "blr": "bengaluru"}
METRO_CENTRES = {"hyderabad": (17.385, 78.4867), "bengaluru": (12.9716, 77.5946), "mumbai": (19.076, 72.8777),
                 "delhi": (28.6315, 77.2167), "chennai": (13.0827, 80.2707), "pune": (18.5204, 73.8567),
                 "kolkata": (22.5726, 88.3639)}
SPELLINGS = {"jewellery": "jewelry", "jeweller": "jewelry", "jewellers": "jewelry", "tyre": "tire", "centre": "center",
             "theatre": "theater", "advocate": "attorney", "lawyer": "attorney", "ca": "accountant",
             "toys": "toy", "plumber": "plumbing", "flower": "flowers", "florist": "flowers", "xerox": "printing"}

_local = threading.local()
_ready = False
_build_lock = threading.Lock()


def ensure() -> bool:
    """Unpack + index on first use. Returns False when the app should run on live servers only."""
    global _ready
    if _ready:
        return True
    with _build_lock:
        if not DB.exists():
            if not PACKED.exists():
                return False
            tmp = DB.with_suffix(f".{os.getpid()}.tmp")
            with lzma.open(PACKED) as src, tmp.open("wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            index(tmp)
            tmp.replace(DB)         # atomic: a crash never leaves a half-built index behind
        _ready = True
    return True


def index(path: Path) -> None:
    con = sqlite3.connect(path)
    con.executescript("""
        pragma journal_mode=off; pragma synchronous=off;
        create index if not exists by_app on places(app, lat);
        alter table areas add column norm;
        update areas set norm=lower(replace(replace(name,'.',''),'-',' '));
        create index by_norm on areas(norm);
        create index by_lat on areas(lat);
        create virtual table names using fts5(name, cat, content='', tokenize='unicode61');
        insert into names(rowid, name, cat) select id, name, replace(cat,'_',' ') from places;
        create virtual table vocab using fts5vocab(names, row);
        create table cats as select distinct replace(cat,'_',' ') cat from places where src='overture';
        analyze;""")
    con.commit()
    con.close()


def _con() -> sqlite3.Connection:
    con = getattr(_local, "con", None)
    if con is None or _local.path != DB:
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, check_same_thread=False)
        con.row_factory = sqlite3.Row
        _local.con, _local.path = con, DB
    return con


def _rows(sql: str, args=()) -> list[sqlite3.Row]:
    return _con().execute(sql, args).fetchall()


def _box(lat: float, lon: float, radius: float) -> tuple[int, int, int, int]:
    dy = radius / 111_000
    dx = dy / max(math.cos(math.radians(lat)), 0.01)
    return tuple(round(v * 1e5) for v in (lat - dy, lat + dy, lon - dx, lon + dx))


def covers(lat: float, lon: float) -> bool:
    return _ready and bool(_rows("select 1 from metros where ? between w and e and ? between s and n", (lon, lat)))


def metros() -> list[dict]:
    if not _ready:
        return []
    return [{"name": r["name"].title(), "lat": METRO_CENTRES[r["name"]][0], "lon": METRO_CENTRES[r["name"]][1]}
            for r in _rows("select name from metros") if r["name"] in METRO_CENTRES]


# ---------------------------------------------------------------- places

def _place(r: sqlite3.Row, lat: float, lon: float) -> dict:
    plat, plon = r["lat"] / 1e5, r["lon"] / 1e5
    query = quote_plus(f"{r['name']} {r['addr'] or f'{plat},{plon}'}")
    return {
        "id": f"p{r['id']}", "name": r["name"], "kind": r["cat"].split(";")[0].replace("_", " "), "lat": plat, "lon": plon,
        "distance_m": round(haversine_m(lat, lon, plat, plon)), "address": r["addr"] or "", "phone": r["phone"],
        "website": r["web"], "opening_hours": r["hours"], "is_24_7": r["hours"] == "24/7", "cuisine": None,
        "confidence": r["conf"], "directions_url": f"https://www.google.com/maps/dir/?api=1&destination={plat},{plon}",
        "more_url": f"https://www.google.com/maps/search/?api=1&query={query}",
    }


def fts(words: list[str], column: str | None = None) -> str:
    """Words -> a safe FTS5 query: every word is quoted, so user text can never be query syntax."""
    terms = []
    for w in words:
        for token in re.findall(r"\w+", w.lower()):
            forms = {token, SPELLINGS.get(token, token)}
            if len(token) > 4 and token.endswith("s"):
                forms.add(token[:-1])
            terms.append("(" + " OR ".join(f'"{f}"*' if len(f) > 3 else f'"{f}"' for f in sorted(forms)) + ")")
    query = " AND ".join(terms)
    return f"{column} : ({query})" if column and query else query


def find(app: str | None, words: list[str], lat: float, lon: float, radius: int, limit: int = 400) -> list[dict]:
    """Places in a category and/or matching words. Deduplicated; order is decided by the caller."""
    s, n, w, e = _box(lat, lon, radius)
    sql, args = "select p.* from places p where p.lat between ? and ? and p.lon between ? and ?", [s, n, w, e]
    if app:
        sql += " and p.app=?"
        args.append(app)
    if words:
        query = fts(words)
        if not query:
            return []
        sql += " and p.id in (select rowid from names where names match ?)"
        args.append(query)
    scale = math.cos(math.radians(lat))
    sql += " order by (p.lat-?)*(p.lat-?)+(p.lon-?)*(p.lon-?)*? limit ?"
    y, x = round(lat * 1e5), round(lon * 1e5)
    out, seen = [], set()
    for r in _rows(sql, (*args, y, y, x, x, scale * scale, limit)):
        p = _place(r, lat, lon)
        # The same shop often arrives twice from different sources, a few metres apart.
        sig = (re.sub(r"\W+", "", p["name"].lower()), round(p["lat"] * 500), round(p["lon"] * 500))
        if p["distance_m"] <= radius and sig not in seen:
            seen.add(sig)
            out.append(p)
    return out


def known_words(words: list[str], app: str | None, lat: float, lon: float) -> bool:
    """Do these words name something real around here (a brand, a shop type)? If so, no LLM is needed."""
    if not _ready or not words or not covers(lat, lon):
        return False
    query = fts(words) if app else fts(words, "cat")
    if not query:
        return False
    if not app:
        if _rows("select 1 from names where names match ? limit 1", (query,)):
            return True                                  # "mattress", "toy store": an actual place type
        query = fts(words, "name")
    s, n, w, e = _box(lat, lon, 15_000)
    if not app and any(_norm(r["name"]) == " ".join(words) for r in _rows(
            "select p.name from places p where p.id in (select rowid from names where names match ?) "
            "and p.lat between ? and ? and p.lon between ? and ? limit 200", (query, s, n, w, e))):
        return True                                      # "ikea": a place with exactly this name
    sql = "select count(*) c from (select 1 from places p where p.id in (select rowid from names where names match ?) " \
          "and p.lat between ? and ? and p.lon between ? and ?" + (" and p.app=?" if app else "") + " limit 3)"
    return _rows(sql, (query, s, n, w, e, *([app] if app else [])))[0]["c"] >= (1 if app else 3)


def is_name(text: str, lat: float | None, lon: float | None) -> bool:
    """Is this exactly the name of a place around here? True for every suggestion we offered ourselves."""
    query = fts([text], "name")
    if not query or lat is None or lon is None or not covers(lat, lon):
        return False
    s, n, w, e = _box(lat, lon, 15_000)
    rows = _rows("select p.name from places p where p.id in (select rowid from names where names match ? limit 2000) "
                 "and p.lat between ? and ? and p.lon between ? and ?", (query, s, n, w, e))
    return any(_norm(r["name"]) == _norm(text) for r in rows)


def suggest(text: str, lat: float | None, lon: float | None, limit: int = 4) -> list[dict]:
    """Type-ahead over real place names nearby. Free, so it can run on every keystroke."""
    query = fts([text], "name")
    if not _ready or not query or lat is None or not covers(lat, lon):
        return []
    s, n, w, e = _box(lat, lon, 8000)
    rows = _rows("select p.* from places p where p.id in (select rowid from names where names match ? limit 4000) "
                 "and p.lat between ? and ? and p.lon between ? and ? order by p.conf desc limit 60", (query, s, n, w, e))
    found = sorted((_place(r, lat, lon) for r in rows), key=lambda p: p["distance_m"])
    out, names = [], set()
    for p in found:
        if p["name"].lower() not in names:
            names.add(p["name"].lower())
            out.append({"name": p["name"], "kind": p["kind"], "distance_m": p["distance_m"]})
    return out[:limit]


# ---------------------------------------------------------------- areas (offline geocoder)

def _norm(text: str) -> str:
    t = " ".join(re.sub(r"[^\w\s]", " ", text.lower()).split())
    return CITY_ALIASES.get(t, t)


def _best_area(name: str, bias: tuple[float, float] | None) -> sqlite3.Row | None:
    rows = _rows("select * from areas where norm=? or norm=?", (name, name.replace(" ", "")))
    if not rows and bias:       # typo: compare with the names within ~45 km
        s, n, w, e = _box(*bias, 45_000)
        near = _rows("select * from areas where lat between ? and ? and lon between ? and ?", (s, n, w, e))
        close = difflib.get_close_matches(name, {r["norm"] for r in near}, 1, 0.82)
        rows = [r for r in near if close and r["norm"] == close[0]]
    if not rows:
        return None
    size = {"city": 0, "town": 1, "area": 2, "village": 3}

    def rank(r):
        d = haversine_m(*bias, r["lat"] / 1e5, r["lon"] / 1e5) if bias else 0
        local = bool(bias) and d < 60_000
        return (not local, size[r["kind"]] if not local else d, -(r["pop"] or 0))
    return min(rows, key=rank)


def _result(lat: float, lon: float, label: str) -> dict:
    return {"lat": lat, "lon": lon, "label": label}


def geocode(text: str, bias: tuple[float, float] | None = None) -> dict | None:
    """"Madhapur, Hyderabad", "banjra hills" or "Charminar" -> coordinates. None when unsure."""
    if not _ready:
        return None
    parts = [p for p in map(_norm, text.split(",")) if p and p != "india"]
    if not parts:
        return None
    for city in [*METRO_CENTRES, *CITY_ALIASES]:      # "madhapur hyderabad" without the comma
        if len(parts) == 1 and parts[0].endswith(f" {city}"):
            parts = [parts[0][: -len(city) - 1], CITY_ALIASES.get(city, city)]
    if parts[0] in METRO_CENTRES:
        return _result(*METRO_CENTRES[parts[0]], parts[0].title())
    for part in parts[1:]:          # the named city beats the visitor's own location
        if part in METRO_CENTRES:
            bias = METRO_CENTRES[part]
            break
        if (town := _best_area(part, None)) and town["kind"] in ("city", "town"):
            bias = (town["lat"] / 1e5, town["lon"] / 1e5)
            break
    area = _best_area(parts[0], bias)
    far = area and bias and haversine_m(*bias, area["lat"] / 1e5, area["lon"] / 1e5) > 60_000
    # A famous landmark nearby ("Charminar") beats a same-named village three states away.
    if bias and covers(*bias) and (not area or (far and area["kind"] in ("area", "village"))) and (spot := _landmark(parts[0], bias)):
        return spot
    if area and not (far and area["kind"] in ("area", "village")):
        lat, lon = area["lat"] / 1e5, area["lon"] / 1e5
        city = city_of(lat, lon)
        return _result(lat, lon, area["name"] if not city or city == area["name"] else f"{area['name']}, {city}")
    return None


def _landmark(name: str, bias: tuple[float, float]) -> dict | None:
    s, n, w, e = _box(*bias, 40_000)
    query = fts([name], "name")
    if not query:
        return None
    rows = _rows("select * from places where id in (select rowid from names where names match ? limit 3000) "
                 "and lat between ? and ? and lon between ? and ? order by conf desc limit 200", (query, s, n, w, e))
    if not rows:
        return None
    public = ("historic_site", "monument", "train_station", "metro_station", "shopping_mall", "airport", "museum",
              "college_university", "lake", "park", "stadium_arena", "hospital", "bus_station")

    def rank(r):
        plain = _norm(r["name"])
        return (plain != name, r["cat"] not in public, len(plain), -r["conf"])
    best = min(rows, key=rank)
    if difflib.SequenceMatcher(None, _norm(best["name"]), name).ratio() < 0.6:
        return None
    lat, lon = best["lat"] / 1e5, best["lon"] / 1e5
    city = city_of(lat, lon)
    return _result(lat, lon, f"{best['name']}, {city}" if city else best["name"])


def city_of(lat: float, lon: float) -> str | None:
    hit = _rows("select name from metros where ? between w and e and ? between s and n", (lon, lat))
    return hit[0]["name"].title() if hit else None


def reverse(lat: float, lon: float) -> str | None:
    if not _ready:
        return None
    s, n, w, e = _box(lat, lon, 12_000)
    near = [(haversine_m(lat, lon, r["lat"] / 1e5, r["lon"] / 1e5), r) for r in
            _rows("select * from areas where lat between ? and ? and lon between ? and ?", (s, n, w, e))]
    if not near:
        return None
    hoods = [x for x in near if x[1]["kind"] == "area" and x[0] < 3000]
    towns = [x for x in near if x[1]["kind"] in ("city", "town")]
    first = min(hoods or near, key=lambda x: x[0])[1]["name"]
    city = city_of(lat, lon) or (min(towns, key=lambda x: x[0])[1]["name"] if towns else None)
    return first if not city or city == first else f"{first}, {city}"


if __name__ == "__main__":
    print("place index ready" if ensure() else "no packed data found; the app will use live map servers")
