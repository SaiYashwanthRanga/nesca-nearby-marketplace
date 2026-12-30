"""Turn a plain-language request into a structured place search.

"pharmacies near me"              -> category=pharmacy, place=None
"24 hour pharmacy in Banjara Hills" -> category=pharmacy, place="Banjara Hills", only_24_7
"biryani within 3 km"             -> category=restaurant, keywords=["biryani"], radius=3000

Rules run first: they are free, instant and predictable. If OPENAI_API_KEY is
set, an LLM parser is tried for requests the rules cannot classify, and its
output is checked against the same category list, so it can never invent a
category the search layer does not understand.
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

    @property
    def label(self) -> str:
        if self.category:
            return CATEGORIES[self.category][0]
        return " ".join(self.keywords) or self.raw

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


LLM_SCHEMA = {
    "name": "place_search",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "category": {"type": ["string", "null"], "enum": [*CATEGORIES.keys(), None]},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "place": {"type": ["string", "null"]},
            "radius_km": {"type": ["number", "null"]},
            "only_24_7": {"type": "boolean"},
        },
        "required": ["category", "keywords", "place", "radius_km", "only_24_7"],
    },
}


async def parse_llm(query: str, client: httpx.AsyncClient) -> SearchIntent | None:
    """Optional: ask gpt-4o-mini for a structured intent. Returns None on any failure."""
    key = os.getenv("OPENAI_API_KEY")
    if not key:
        return None
    try:
        resp = await client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}"},
            timeout=8,
            json={
                "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                "temperature": 0,
                "response_format": {"type": "json_schema", "json_schema": LLM_SCHEMA},
                "messages": [
                    {"role": "system", "content": (
                        "Map a local-search request to a category from the enum, or null if none fits. "
                        "keywords: specific things to match in business names (e.g. a brand or dish), else []. "
                        "place: an explicit neighbourhood/city mentioned, else null ('near me' is null). "
                        "radius_km only if the user states a distance.")},
                    {"role": "user", "content": query},
                ],
            },
        )
        resp.raise_for_status()
        data = json.loads(resp.json()["choices"][0]["message"]["content"])
    except Exception:
        return None
    category = data.get("category")
    if category not in CATEGORIES:
        category = None
    intent = SearchIntent(raw=query, category=category, keywords=[k.lower() for k in data.get("keywords", [])][:3],
                          place=data.get("place"), only_24_7=bool(data.get("only_24_7")), parser="llm")
    if data.get("radius_km"):
        intent.radius_m = int(min(max(data["radius_km"] * 1000, 200), MAX_RADIUS_M))
        intent.radius_explicit = True
    return intent


async def parse(query: str, client: httpx.AsyncClient) -> SearchIntent:
    intent = parse_rules(query)
    if intent.category is None:
        llm = await parse_llm(query, client)
        if llm and (llm.category or llm.keywords):
            return llm
    return intent
