"""Turn a plain-language request into a structured place search.

"pharmacies near me"              -> category=pharmacy, place=None
"24 hour pharmacy in Banjara Hills" -> category=pharmacy, place="Banjara Hills", only_24_7
"biryani within 3 km"             -> category=restaurant, keywords=["biryani"], radius=3000

Cheapest step that can answer wins:
  1. rules (free, instant) when they account for every word of the request
  2. the answer cache (free): someone already asked this
  3. the LLM, for typos, other languages, symptoms and situations ("my tooth is paining")
The LLM's output is validated against the same category list, so it can never
produce a search the backend can't run. If it is off, over budget or down, the
rules answer takes over.
"""

import difflib
import json
import re
from dataclasses import dataclass, field

import httpx

from . import llm, localdata

# category -> (label, OSM tag filters, trigger words)
# Tag filters are (key, value-regex) pairs that become Overpass selectors.
CATEGORIES: dict[str, tuple[str, list[tuple[str, str]], list[str]]] = {
    "pharmacy": ("Pharmacies", [("amenity", "pharmacy"), ("shop", "chemist")],
                 ["pharmacy", "pharmacies", "chemist", "medical store", "medical shop", "medicine", "drugstore", "medicines", "tablets"]),
    "hospital": ("Hospitals & clinics", [("amenity", "hospital|clinic|doctors")],
                 ["hospital", "clinic", "doctor", "emergency", "health", "physician", "fever", "injury"]),
    "dentist": ("Dentists", [("amenity", "dentist")], ["dentist", "dental", "teeth", "toothache", "tooth pain"]),
    "atm": ("ATMs", [("amenity", "atm")], ["atm", "cash machine", "withdraw cash", "need cash", "withdraw money"]),
    "bank": ("Banks", [("amenity", "bank")], ["bank"]),
    "grocery": ("Groceries", [("shop", "supermarket|convenience|greengrocer|grocery")],
                ["grocery", "groceries", "supermarket", "kirana", "vegetables", "general store", "convenience"]),
    "restaurant": ("Restaurants", [("amenity", "restaurant|fast_food|food_court")],
                   ["restaurant", "food", "eat", "dinner", "lunch", "biryani", "pizza", "burger", "dosa", "meals",
                    "hungry", "tiffin", "breakfast", "dhaba"]),
    "cafe": ("Cafés", [("amenity", "cafe")], ["cafe", "café", "coffee", "tea"]),
    "bakery": ("Bakeries", [("shop", "bakery|pastry")], ["bakery", "bakeries", "cake", "bread"]),
    "fuel": ("Fuel stations", [("amenity", "fuel")], ["petrol", "fuel", "gas station", "diesel", "bunk", "petrol station", "fuel station"]),
    "ev_charging": ("EV charging", [("amenity", "charging_station")], ["ev charging", "charging station", "charger"]),
    "hotel": ("Hotels & stays", [("tourism", "hotel|guest_house|hostel")], ["hotel", "stay", "lodge", "hostel", "guest house"]),
    "gym": ("Gyms", [("leisure", "fitness_centre|sports_centre")], ["gym", "fitness", "workout"]),
    "salon": ("Salons", [("shop", "hairdresser|beauty")], ["salon", "haircut", "barber", "hair cut", "beauty parlour", "parlor", "spa"]),
    "car_repair": ("Vehicle repair", [("shop", "car_repair|motorcycle_repair|tyres")],
                   ["mechanic", "car repair", "bike repair", "garage", "puncture", "tyre", "bike service", "car service"]),
    "vet": ("Vets & pet shops", [("amenity", "veterinary"), ("shop", "pet")], ["vet", "veterinary", "pet"]),
    "mobile": ("Mobile & electronics", [("shop", "mobile_phone|electronics|computer")],
               ["mobile shop", "phone repair", "electronics", "laptop", "computer shop"]),
    "clothes": ("Clothing", [("shop", "clothes|tailor|shoes")], ["clothes", "clothing", "tailor", "shoes", "boutique"]),
    "hardware": ("Hardware", [("shop", "hardware|doityourself|paint")], ["hardware", "paint", "plumbing material"]),
    "laundry": ("Laundry", [("shop", "laundry|dry_cleaning")], ["laundry", "dry clean", "ironing"]),
    "books": ("Books & stationery", [("shop", "books|stationery")], ["book", "stationery", "xerox", "printing"]),
    "optician": ("Opticians", [("shop", "optician")], ["optician", "spectacles", "glasses", "eye"]),
    "school": ("Schools & colleges", [("amenity", "school|college|university|kindergarten")],
               ["school", "college", "university"]),
    "worship": ("Places of worship", [("amenity", "place_of_worship")], ["temple", "mosque", "church", "gurudwara"]),
    "park": ("Parks", [("leisure", "park|garden|playground")], ["park", "garden", "playground"]),
    "police": ("Police", [("amenity", "police")], ["police", "police station"]),
    "parking": ("Parking", [("amenity", "parking")], ["parking"]),
    "cinema": ("Cinemas", [("amenity", "cinema")], ["cinema", "movie", "theatre", "theater"]),
}

# Words that carry no search meaning on their own.
FILLER = {"near", "me", "nearby", "around", "close", "closest", "nearest", "to", "the", "a", "an",
          "find", "show", "best", "good", "open", "now", "please", "i", "need", "want", "looking",
          "for", "some", "any", "in", "at", "within", "km", "kms", "m", "hour", "hours", "24", "24x7", "24/7",
          "my", "is", "are", "there", "where", "can", "get", "buy", "of", "on", "and", "or", "with", "from", "by", "it",
          "shop", "shops", "store", "stores", "place", "places", "service", "services", "centre", "center",
          "take", "family", "kids", "parents", "which", "what", "have", "has", "am", "im", "we", "us", "here", "area", "local", "top", "go",
          "all", "night", "late", "right", "currently", "today", "help", "search", "give", "list", "near by", "round", "clock"}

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
    open_now: bool = False
    also: list[str] = field(default_factory=list)        # other needs in the same request ("... and an ATM")
    emergency: str | None = None         # medical | fire | police
    unclear: bool = False                # not a request for a place at all ("hello")
    leftover: list[str] = field(default_factory=list)    # words the rules could not explain

    @property
    def label(self) -> str:
        if self.category:
            return CATEGORIES[self.category][0]
        if self.custom_label and self.custom_label.lower() != "unclear request":
            return self.custom_label
        return " ".join(self.keywords) or self.raw

    def to_dict(self) -> dict:
        return {
            "raw": self.raw, "category": self.category, "label": self.label,
            "keywords": self.keywords, "place": self.place, "radius_m": self.radius_m,
            "only_24_7": self.only_24_7, "parser": self.parser,
            "open_now": self.open_now, "emergency": self.emergency,
            "also": [{"key": k, "label": CATEGORIES[k][0]} for k in self.also],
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


# Life-threatening situations: matched by rules only. Never wait on, or pay for, a model here.
EMERGENCY = [
    ("medical", r"chest pain|heart attack|stroke|unconscious|not breathing|can'?t breathe|bleeding|ambulance|suicid|"
                r"poison|snake ?bite|seizure|overdose|accident|labou?r pain|emergency"),
    ("fire", r"(house|building|shop|kitchen|car) (is )?on fire|fire (accident|brigade|station)|gas leak"),
    ("police", r"robbed|robbery|stolen|theft|being followed|assault|harass|kidnap|attacked"),
]


GREETING = re.compile(r"^(hi+|hello|hey|test|testing|thanks?( you)?|ok(ay)?|namaste|good (morning|evening)|"
                      r"who are you|how are you|what can you do)[\s!.?]*$", re.I)


def emergency_in(text: str) -> str | None:
    return next((kind for kind, pattern in EMERGENCY if re.search(rf"\b(?:{pattern})", text.lower())), None)


_TRIGGER_WORDS = {w for _, _, ts in CATEGORIES.values() for t in ts for w in t.split() if len(w) >= 5}


def _fix_typos(text: str) -> str:
    """"pharmcy" -> "pharmacy". Strict, so that brand names are left alone."""
    def fix(m):
        w = m.group(0)
        if len(w) < 6 or w in FILLER or w in _TRIGGER_WORDS or w.rstrip("s") in _TRIGGER_WORDS:
            return w
        close = difflib.get_close_matches(w, _TRIGGER_WORDS, 1, 0.87)
        return close[0] if close and close[0][0] == w[0] else w
    return re.sub(r"[a-z]+", fix, text)


def parse_rules(query: str) -> SearchIntent:
    raw = query.strip()
    text = raw.lower()
    intent = SearchIntent(raw=raw, emergency=emergency_in(raw), unclear=bool(GREETING.match(raw)))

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

    if re.search(r"\bopen (right )?now\b|\bcurrently open\b|\bstill open\b", text):
        intent.open_now = True
    text = _fix_typos(text)
    parts = [c for c in (_match_category(p)[0] for p in re.split(r"\band\b|\bthen\b|,|&|\+", text)) if c]
    parts = list(dict.fromkeys(parts))
    if len(parts) > 1:                  # "pharmacy and atm": two searches, no LLM needed
        intent.category, intent.also = parts[0], parts[1:3]
    else:
        intent.category, _ = _match_category(text)
    generic = set()
    if intent.category:
        for trig in CATEGORIES[intent.category][2]:
            if trig not in SPECIFIC_TRIGGERS:
                generic.update(trig.split())
    words = re.findall(r"[a-z0-9&'-]+", text)
    for key in intent.also:
        generic.update(w for trig in CATEGORIES[key][2] for w in trig.split())
    intent.leftover = [w for w in words
                       if len(w) > 1 and w not in FILLER and w not in generic
                       and w.removesuffix("s") not in generic and w.removesuffix("es") not in generic]
    intent.keywords = intent.leftover[:3]
    if intent.emergency:                # show the right help straight away, without name filters
        intent.category = "hospital" if intent.emergency == "medical" else "police"
        intent.keywords, intent.leftover, intent.also = [], [], []
    return intent


def rules_suffice(i: SearchIntent, lat: float | None, lon: float | None) -> bool:
    """True when the free parser explained every word, so paying for the LLM would add nothing."""
    if i.emergency or i.unclear:
        return True
    if not i.raw.isascii():             # Hindi, Telugu, Tamil...: the rules only read English
        return False
    here = (lat, lon) if lat is not None and lon is not None else None
    if i.place:
        spot = localdata.geocode(i.place, here)
        if not spot:
            return False
        here = (spot["lat"], spot["lon"])
    if not i.category and re.match(r"(what|who|why|how|when)\b", i.raw.lower()):
        return False                    # a question, not a place name
    unexplained = [w for w in i.leftover if w not in SPECIFIC_TRIGGERS]
    if not unexplained:
        return bool(i.category)
    # "apollo pharmacy", "ikea", "mattress shop": real names or place types in our own index.
    return len(unexplained) <= 2 and here is not None and localdata.known_words(i.leftover, i.category, *here)


# ---------------------------------------------------------------- LLM parser
# The rules above are the safety net. When OPENAI_API_KEY is set, the LLM parses
# first, because people don't type like a keyword table: typos ("pharmcy"),
# Indian English ("medical shop", "petrol bunk", "tiffin centre"), indirect needs
# ("I have a toothache"), brands ("Apollo") and things outside the 28 categories
# ("mattress shop"). Its output is validated before it reaches the search layer.

OSM_KEYS = ["shop", "amenity", "leisure", "tourism", "healthcare", "craft", "office"]
_TAG_VALUE = re.compile(r"^[a-z_]{2,30}$")


def _catalogue() -> str:
    return "\n".join(f"- {key}: {label} (e.g. {', '.join(triggers[:3])})"
                      for key, (label, _, triggers) in CATEGORIES.items())


SYSTEM_PROMPT = f"""You convert one local-search request from a user in India into a structured search \
over OpenStreetMap (OSM) data. Return only the JSON the schema asks for.

Categories you may choose (use the key):
{_catalogue()}

Rules:
1. category: the key that best serves the user's real need (the first one they mention), or null if none truly fits.
   Infer the need from symptoms or situations: "toothache" -> dentist, "fever" -> hospital,
   "flat tyre" -> car_repair, "need cash" -> atm, "hungry" or "dinner with parents" -> restaurant.
   Understand typos, Indian English and Hinglish: "medical shop"/"dawakhana" -> pharmacy,
   "petrol bunk" -> fuel, "kirana" -> grocery, "tiffin centre"/"mess"/"dhaba" -> restaurant.
2. osm_tags: only when category is null. Up to 3 real OSM tags that describe the place,
   e.g. mattress -> shop=bed, jewellery -> shop=jewelry, florist -> shop=florist,
   coworking -> amenity=coworking_space, swimming -> leisure=swimming_pool. Else [].
3. keywords: words that should appear in a place's NAME or cuisine to be a good match:
   a brand ("apollo", "dmart", "starbucks"), a dish or cuisine ("biryani", "south indian" -> "south_indian"),
   or the thing itself when category is null ("mattress"). Lowercase, correctly spelled, max 3.
   Never include who it is for or the occasion ("kids", "parents", "birthday"), or
   generic words like "shop", "place", "near", "best", "open".
4. place: a neighbourhood, landmark or city the user explicitly names, spelled correctly
   ("banjra hils" -> "Banjara Hills"). "near me", "nearby", "around here" -> null.
5. radius_km: only if the user states a distance ("within 3 km" -> 3, "500 m" -> 0.5). "walking distance" -> 1. Else null.
6. only_24_7: true only for "24 hours", "24/7", "all night", "late night", "open now at 3am" and similar.
7. label: 2-4 word plural title for what is being searched, e.g. "Biryani restaurants", "Mattress shops".
8. also: up to 2 extra category keys when the user clearly needs several different things
   ("medicine and then cash" -> category pharmacy, also ["atm"]; "plan a movie date" -> cinema, ["restaurant"]). Else [].
9. open_now: true if they want somewhere open at this moment.
10. The request may be in any language or script. Write keywords, place and label in English.
11. If the request is not a search for a place (e.g. "hello", "what is AI"), return category null,
   osm_tags [], keywords [], label "Unclear request".
"""

FEW_SHOT = [
    ("pharmcy open all nite in banjra hils",
     {"category": "pharmacy", "osm_tags": [], "keywords": [], "place": "Banjara Hills", "radius_km": None,
      "only_24_7": True, "open_now": False, "also": [], "label": "24/7 pharmacies"}),
    ("my tooth is paining badly",
     {"category": "dentist", "osm_tags": [], "keywords": [], "place": None, "radius_km": None,
      "only_24_7": False, "open_now": False, "also": [], "label": "Dentists"}),
    ("good hyderabadi biryani within 3km",
     {"category": "restaurant", "osm_tags": [], "keywords": ["biryani"], "place": None, "radius_km": 3,
      "only_24_7": False, "open_now": False, "also": [], "label": "Biryani restaurants"}),
    ("where can i buy a mattress near Kukatpally",
     {"category": None, "osm_tags": [{"key": "shop", "value": "bed"}, {"key": "shop", "value": "furniture"}],
      "keywords": ["mattress"], "place": "Kukatpally", "radius_km": None, "only_24_7": False,
      "open_now": False, "also": [], "label": "Mattress shops"}),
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
            "open_now": {"type": "boolean"},
            "also": {"type": "array", "items": {"type": "string", "enum": [*CATEGORIES.keys()]}},
            "label": {"type": "string"},
        },
        "required": ["category", "osm_tags", "keywords", "place", "radius_km", "only_24_7", "open_now", "also", "label"],
    },
}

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
                          open_now=bool(data.get("open_now")),
                          also=[k for k in dict.fromkeys(data.get("also") or []) if k in CATEGORIES and k != category][:2],
                          custom_label=None if category else (str(data.get("label") or "")[:40] or None))
    radius = data.get("radius_km")
    if isinstance(radius, (int, float)) and radius > 0:
        intent.radius_m = int(min(max(radius * 1000, 200), MAX_RADIUS_M))
        intent.radius_explicit = True
    return intent


async def parse(query: str, client: httpx.AsyncClient, lat: float | None = None, lon: float | None = None,
                visitor: str = "local") -> SearchIntent:
    """Rules, then cache, then LLM. See the module docstring."""
    rules = parse_rules(query)
    if not rules.emergency and len(query.split()) > 2 and localdata.is_name(query, lat, lon):
        llm.answered["rules"] += 1      # a full business name, e.g. a tapped suggestion
        return SearchIntent(raw=query, keywords=re.findall(r"[a-z0-9]+", query.lower()), custom_label=query.strip())
    if rules_suffice(rules, lat, lon):
        llm.answered["rules"] += 1
        return rules
    data, via = await llm.ask(client, f"intent3:{llm.normalise(query)}", _messages(query), LLM_SCHEMA, visitor=visitor)
    try:
        smart = intent_from_llm(query, data) if data else None
    except (AttributeError, TypeError, KeyError):       # JSON of the wrong shape
        smart = None
    if smart and (smart.category or smart.keywords or smart.osm_tags):
        smart.parser = "cache" if via == "cache" else "llm"
        llm.answered[smart.parser] += 1
        return smart
    llm.answered["rules"] += 1
    if rules.category and rules.leftover:       # don't filter by words that match nothing ("take parents")
        here = (lat, lon) if lat is not None and lon is not None else None
        rules.keywords = [w for w in rules.keywords if w in SPECIFIC_TRIGGERS
                          or (here and localdata.known_words([w], rules.category, *here))]
    if smart:
        if not rules.category and not rules.place:
            rules.unclear = True            # the model read it and found no place to look for
        if smart.place and not rules.place:     # keep a corrected place name even if the rest was unclear
            rules.place = smart.place
    return rules
