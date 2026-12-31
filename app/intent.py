"""Turn a plain-language request into a structured place search.

"pharmacies near me"              -> category=pharmacy, place=None
"24 hour pharmacy in Banjara Hills" -> category=pharmacy, place="Banjara Hills", only_24_7
"biryani within 3 km"             -> category=restaurant, keywords=["biryani"], radius=3000

If OPENAI_API_KEY is set, an LLM (gpt-4o-mini, strict JSON schema, few-shot
prompt) parses first; its output is validated against the same category list
and a safe OSM tag pattern, so it can never produce a search the backend can't
run. The rules parser is the free, instant fallback when there is no key, the
call fails or times out.
"""

import json
import os
import re
from dataclasses import dataclass, field

import httpx

# category -> (label, OSM tag filters, trigger words)
# Tag filters are (key, value-regex) pairs that become Overpass selectors.
CATEGORIES: dict[str, tuple[str, list[tuple[str, str]], list[str]]] = {
    "pharmacy": ("Pharmacies", [("amenity", "pharmacy"), ("shop", "chemist")],
                 ["pharmacy", "pharmacies", "chemist", "medical store", "medical shop", "medicine", "drugstore"]),
    "hospital": ("Hospitals & clinics", [("amenity", "hospital|clinic|doctors")],
                 ["hospital", "clinic", "doctor", "emergency", "health", "physician"]),
    "dentist": ("Dentists", [("amenity", "dentist")], ["dentist", "dental", "teeth"]),
    "atm": ("ATMs", [("amenity", "atm")], ["atm", "cash machine", "withdraw cash"]),
    "bank": ("Banks", [("amenity", "bank")], ["bank"]),
    "grocery": ("Groceries", [("shop", "supermarket|convenience|greengrocer|grocery")],
                ["grocery", "groceries", "supermarket", "kirana", "vegetables", "general store", "convenience"]),
    "restaurant": ("Restaurants", [("amenity", "restaurant|fast_food|food_court")],
                   ["restaurant", "food", "eat", "dinner", "lunch", "biryani", "pizza", "burger", "dosa", "meals"]),
    "cafe": ("Cafés", [("amenity", "cafe")], ["cafe", "café", "coffee", "tea"]),
    "bakery": ("Bakeries", [("shop", "bakery|pastry")], ["bakery", "bakeries", "cake", "bread"]),
    "fuel": ("Fuel stations", [("amenity", "fuel")], ["petrol", "fuel", "gas station", "diesel", "bunk"]),
    "ev_charging": ("EV charging", [("amenity", "charging_station")], ["ev charging", "charging station", "charger"]),
    "hotel": ("Hotels & stays", [("tourism", "hotel|guest_house|hostel")], ["hotel", "stay", "lodge", "hostel", "guest house"]),
    "gym": ("Gyms", [("leisure", "fitness_centre|sports_centre")], ["gym", "fitness", "workout"]),
    "salon": ("Salons", [("shop", "hairdresser|beauty")], ["salon", "haircut", "barber", "beauty parlour", "parlor", "spa"]),
    "car_repair": ("Vehicle repair", [("shop", "car_repair|motorcycle_repair|tyres")],
                   ["mechanic", "car repair", "bike repair", "garage", "puncture", "tyre"]),
    "vet": ("Vets & pet shops", [("amenity", "veterinary"), ("shop", "pet")], ["vet", "veterinary", "pet"]),
    "mobile": ("Mobile & electronics", [("shop", "mobile_phone|electronics|computer")],
               ["mobile shop", "phone repair", "electronics", "laptop", "computer shop"]),
    "clothes": ("Clothing", [("shop", "clothes|tailor|shoes")], ["clothes", "clothing", "tailor", "shoes", "boutique"]),
    "hardware": ("Hardware", [("shop", "hardware|doityourself|paint")], ["hardware", "plumber", "electrician", "paint"]),
    "laundry": ("Laundry", [("shop", "laundry|dry_cleaning")], ["laundry", "dry clean", "ironing"]),
    "books": ("Books & stationery", [("shop", "books|stationery")], ["book", "stationery", "xerox", "printing"]),
    "optician": ("Opticians", [("shop", "optician")], ["optician", "spectacles", "glasses", "eye"]),
    "school": ("Schools & colleges", [("amenity", "school|college|university|kindergarten")],
               ["school", "college", "university"]),
    "worship": ("Places of worship", [("amenity", "place_of_worship")], ["temple", "mosque", "church", "gurudwara"]),
    "park": ("Parks", [("leisure", "park|garden|playground")], ["park", "garden", "playground"]),
    "police": ("Police", [("amenity", "police")], ["police"]),
    "parking": ("Parking", [("amenity", "parking")], ["parking"]),
    "cinema": ("Cinemas", [("amenity", "cinema")], ["cinema", "movie", "theatre", "theater"]),
}

# Words that carry no search meaning on their own.
FILLER = {"near", "me", "nearby", "around", "close", "closest", "nearest", "to", "the", "a", "an",
          "find", "show", "best", "good", "open", "now", "please", "i", "need", "want", "looking",
          "for", "some", "any", "in", "at", "within", "km", "kms", "m", "hour", "hours", "24", "24x7", "24/7"}

DEFAULT_RADIUS_M = 2000
MAX_RADIUS_M = 15000


@dataclass
class SearchIntent:
    raw: str
    category: str | None = None          # key into CATEGORIES
    keywords: list[str] = field(default_factory=list)  # free-text name match
    place: str | None = None             # "in Banjara Hills" -> geocode this instead of user location
    radius_m: int = DEFAULT_RADIUS_M
    radius_explicit: bool = False
    only_24_7: bool = False
    parser: str = "rules"
    osm_tags: list[tuple[str, str]] = field(default_factory=list)  # LLM-chosen tags when no category fits
    custom_label: str | None = None

    @property
    def label(self) -> str:
        if self.category:
            return CATEGORIES[self.category][0]
        return self.custom_label or " ".join(self.keywords) or self.raw

    def to_dict(self) -> dict:
        return {
            "raw": self.raw, "category": self.category, "label": self.label,
            "keywords": self.keywords, "place": self.place, "radius_m": self.radius_m,
            "only_24_7": self.only_24_7, "parser": self.parser,
        }


# Trigger words that are also useful to match against names/cuisine tags.
SPECIFIC_TRIGGERS = {"biryani", "pizza", "burger", "dosa", "coffee", "tea", "cake", "temple", "mosque",
                     "church", "gurudwara", "tyre", "puncture", "xerox", "printing", "tailor", "shoes"}


def _match_category(text: str) -> tuple[str | None, str | None]:
    best, best_word = None, ""
    for key, (_, _, triggers) in CATEGORIES.items():
        for word in triggers:
            # Word-boundary match, allowing a plural "s"/"es".
            if re.search(rf"\b{re.escape(word)}(e?s)?\b", text) and len(word) > len(best_word):
                best, best_word = key, word  # prefer the most specific trigger
    return best, best_word or None


def parse_rules(query: str) -> SearchIntent:
    raw = query.strip()
    text = raw.lower()
    intent = SearchIntent(raw=raw)

    m = re.search(r"(?:within|under|in)?\s*(\d+(?:\.\d+)?)\s*(km|kms|kilometers?|m|meters?|metres?)\b", text)
    if m:
        value = float(m.group(1))
        meters = value * 1000 if m.group(2).startswith("k") else value
        intent.radius_m = int(min(max(meters, 200), MAX_RADIUS_M))
        intent.radius_explicit = True
        text = text.replace(m.group(0), " ")

    if re.search(r"\b(24\s*/\s*7|24x7|24\s*hours?|all night|round the clock)\b", text):
        intent.only_24_7 = True

    # "... in Banjara Hills" / "... near Charminar" (but not "near me")
    m = re.search(r"\b(?:in|near|around|at)\s+(?!me\b|by\b)([a-z][a-z .,'-]{2,})$", text)
    if m:
        intent.place = raw[m.start(1):m.end(1)].strip(" ,.")
        text = text[: m.start()]

    intent.category, _ = _match_category(text)
    generic = set()
    if intent.category:
        for trig in CATEGORIES[intent.category][2]:
            if trig not in SPECIFIC_TRIGGERS:
                generic.update(trig.split())
    words = re.findall(r"[a-z0-9&'-]+", text)
    intent.keywords = [w for w in words
                       if len(w) > 1 and w not in FILLER and w not in generic
                       and w.removesuffix("s") not in generic and w.removesuffix("es") not in generic][:3]
    return intent


# ---------------------------------------------------------------- LLM parser
# The rules above are the safety net. When OPENAI_API_KEY is set, the LLM parses
# first, because people don't type like a keyword table: typos ("pharmcy"),
# Indian English ("medical shop", "petrol bunk", "tiffin centre"), indirect needs
# ("I have a toothache"), brands ("Apollo") and things outside the 28 categories
# ("mattress shop"). Its output is validated before it reaches the search layer.

OSM_KEYS = ["shop", "amenity", "leisure", "tourism", "healthcare", "craft", "office"]
_TAG_VALUE = re.compile(r"^[a-z_]{2,30}$")


def _catalogue() -> str:
    return "\n".join(f"- {key}: {label} (e.g. {', '.join(triggers[:5])})"
                      for key, (label, _, triggers) in CATEGORIES.items())


SYSTEM_PROMPT = f"""You convert one local-search request from a user in India into a structured search \
over OpenStreetMap (OSM) data. Return only the JSON the schema asks for.

Categories you may choose (use the key):
{_catalogue()}

Rules:
1. category: the key that best serves the user's real need, or null if none truly fits.
   Infer the need from symptoms or situations: "toothache" -> dentist, "fever" -> hospital,
   "flat tyre" -> car_repair, "need cash" -> atm, "hungry" -> restaurant.
   Understand typos, Indian English and Hinglish: "medical shop"/"dawakhana" -> pharmacy,
   "petrol bunk" -> fuel, "kirana" -> grocery, "tiffin centre"/"mess"/"dhaba" -> restaurant.
2. osm_tags: only when category is null. Up to 3 real OSM tags that describe the place,
   e.g. mattress -> shop=bed, jewellery -> shop=jewelry, florist -> shop=florist,
   coworking -> amenity=coworking_space, swimming -> leisure=swimming_pool. Else [].
3. keywords: words that should appear in a place's NAME or cuisine to be a good match:
   a brand ("apollo", "dmart", "starbucks"), a dish or cuisine ("biryani", "south indian" -> "south_indian"),
   or the thing itself when category is null ("mattress"). Lowercase, correctly spelled, max 3.
   Never include generic words like "shop", "store", "near", "best", "good", "open".
4. place: a neighbourhood, landmark or city the user explicitly names, spelled correctly
   ("banjra hils" -> "Banjara Hills"). "near me", "nearby", "around here" -> null.
5. radius_km: only if the user states a distance ("within 3 km" -> 3, "500 m" -> 0.5). "walking distance" -> 1. Else null.
6. only_24_7: true only for "24 hours", "24/7", "all night", "late night", "open now at 3am" and similar.
7. label: 2-4 word plural title for what is being searched, e.g. "Biryani restaurants", "Mattress shops".
8. If the request is not a search for a place (e.g. "hello", "what is AI"), return category null,
   osm_tags [], keywords [], label "Unclear request".
"""

FEW_SHOT = [
    ("pharmcy open all nite in banjra hils",
     {"category": "pharmacy", "osm_tags": [], "keywords": [], "place": "Banjara Hills", "radius_km": None,
      "only_24_7": True, "label": "24/7 pharmacies"}),
    ("my tooth is paining badly",
     {"category": "dentist", "osm_tags": [], "keywords": [], "place": None, "radius_km": None,
      "only_24_7": False, "label": "Dentists"}),
    ("good hyderabadi biryani within 3km",
     {"category": "restaurant", "osm_tags": [], "keywords": ["biryani"], "place": None, "radius_km": 3,
      "only_24_7": False, "label": "Biryani restaurants"}),
    ("where can i buy a mattress near Kukatpally",
     {"category": None, "osm_tags": [{"key": "shop", "value": "bed"}, {"key": "shop", "value": "furniture"}],
      "keywords": ["mattress"], "place": "Kukatpally", "radius_km": None, "only_24_7": False,
      "label": "Mattress shops"}),
]

LLM_SCHEMA = {
    "name": "place_search",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "category": {"type": ["string", "null"], "enum": [*CATEGORIES.keys(), None]},
            "osm_tags": {"type": "array", "items": {
                "type": "object", "additionalProperties": False,
                "properties": {"key": {"type": "string", "enum": OSM_KEYS}, "value": {"type": "string"}},
                "required": ["key", "value"]}},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "place": {"type": ["string", "null"]},
            "radius_km": {"type": ["number", "null"]},
            "only_24_7": {"type": "boolean"},
            "label": {"type": "string"},
        },
        "required": ["category", "osm_tags", "keywords", "place", "radius_km", "only_24_7", "label"],
    },
}

_llm_cache: dict[str, SearchIntent] = {}


def _messages(query: str) -> list[dict]:
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    for q, a in FEW_SHOT:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a)}]
    return msgs + [{"role": "user", "content": query}]


def intent_from_llm(query: str, data: dict) -> SearchIntent:
    """Validate the model's JSON. Anything malformed is dropped, never passed to Overpass."""
    category = data.get("category") if data.get("category") in CATEGORIES else None
    tags = []
    if not category:
        for t in data.get("osm_tags") or []:
            if t.get("key") in OSM_KEYS and _TAG_VALUE.match(str(t.get("value", ""))):
                tags.append((t["key"], t["value"]))
    keywords = []
    for k in data.get("keywords") or []:
        k = re.sub(r"[^a-z0-9 _]", "", str(k).lower()).strip()
        if k and k not in FILLER and k not in keywords:
            keywords.append(k)
    place = (data.get("place") or "").strip() or None
    if place and place.lower() in {"me", "near me", "nearby", "here", "around here", "current location"}:
        place = None
    intent = SearchIntent(raw=query, category=category, keywords=keywords[:3], place=place,
                          osm_tags=tags[:3], only_24_7=bool(data.get("only_24_7")), parser="llm",
                          custom_label=None if category else (str(data.get("label") or "")[:40] or None))
    radius = data.get("radius_km")
    if isinstance(radius, (int, float)) and radius > 0:
        intent.radius_m = int(min(max(radius * 1000, 200), MAX_RADIUS_M))
        intent.radius_explicit = True
    return intent


async def parse_llm(query: str, client: httpx.AsyncClient) -> SearchIntent | None:
    """Ask the model for a structured intent. Returns None on any failure (the rules take over)."""
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        return None
    cache_key = " ".join(query.lower().split())
    if cache_key in _llm_cache:
        return _llm_cache[cache_key]
    try:
        resp = await client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            timeout=8,
            json={
                "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                "temperature": 0,
                "response_format": {"type": "json_schema", "json_schema": LLM_SCHEMA},
                "messages": _messages(query),
            },
        )
        resp.raise_for_status()
        data = json.loads(resp.json()["choices"][0]["message"]["content"])
    except Exception:
        return None
    intent = intent_from_llm(query, data)
    if len(_llm_cache) > 500:
        _llm_cache.clear()
    _llm_cache[cache_key] = intent
    return intent


def llm_enabled() -> bool:
    return bool(os.getenv("OPENAI_API_KEY"))


async def parse(query: str, client: httpx.AsyncClient) -> SearchIntent:
    """LLM first when configured (it understands people); rules as the instant, free fallback."""
    llm = await parse_llm(query, client)
    if llm and (llm.category or llm.keywords or llm.osm_tags):
        return llm
    rules = parse_rules(query)
    if llm and llm.place and not rules.place:   # keep a corrected place name even if the rest was unclear
        rules.place = llm.place
    return rules
