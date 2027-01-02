"""Is a place open now? Evaluates the common subset of OpenStreetMap `opening_hours`.

Handles "24/7", "Mo-Sa 09:00-21:00; Su off", "10:00-14:00,17:00-23:30" and spans past midnight.
Anything fancier (holidays, sunrise, week numbers) returns None: saying "unknown" beats guessing.
"""

import re
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
DAYS = ["mo", "tu", "we", "th", "fr", "sa", "su"]
_DAY = r"(?:mo|tu|we|th|fr|sa|su)"
_RULE = re.compile(rf"^(?P<days>{_DAY}(?:\s*[-,]\s*{_DAY})*)?\s*:?\s*(?P<rest>off|closed|24/7|[\d:,\s\-+]+)$")
_SPAN = re.compile(r"^(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})$")


def _days(text: str | None) -> set[int]:
    if not text:
        return set(range(7))
    out: set[int] = set()
    for part in re.split(r"\s*,\s*", text):
        ends = [DAYS.index(d) for d in re.findall(_DAY, part)]
        if len(ends) == 2:
            a, b = ends
            out |= {(a + i) % 7 for i in range((b - a) % 7 + 1)}
        else:
            out |= set(ends)
    return out


def _week(text: str) -> dict[int, list[tuple[int, int]]] | None:
    """Day -> [(open, close)] in minutes; close may exceed 1440 when it runs past midnight."""
    week: dict[int, list[tuple[int, int]]] = {d: [] for d in range(7)}
    for raw in filter(None, (r.strip() for r in text.lower().split(";"))):
        if re.fullmatch(r"ph\s+(off|closed)", raw):
            continue        # public holidays: ignored, the day's usual hours are shown
        m = _RULE.match(raw)
        if not m:
            return None
        spans = []
        rest = m["rest"].strip()
        if rest == "24/7":
            spans = [(0, 1440)]
        elif rest not in ("off", "closed"):
            for piece in rest.split(","):
                s = _SPAN.match(piece.strip())
                if not s:
                    return None
                start, end = int(s[1]) * 60 + int(s[2]), int(s[3]) * 60 + int(s[4])
                spans.append((start, end if end > start else end + 1440))
        for d in _days(m["days"]):
            week[d] = spans     # later rules override earlier ones, as in the OSM spec
    return week


def _clock(minutes: int) -> str:
    h, m = divmod(minutes % 1440, 60)
    return f"{h % 12 or 12}{f':{m:02d}' if m else ''} {'am' if h < 12 else 'pm'}"


def status(text: str | None, now: datetime | None = None) -> dict | None:
    """{"open": bool, "text": "Open until 9 pm"} or None when the hours are missing or not understood."""
    week = _week(text) if text else None
    if week is None:
        return None
    now = now or datetime.now(IST)
    minute, day = now.hour * 60 + now.minute, now.weekday()
    for start, end in week[day]:
        if start <= minute < end:
            always = (end - start) >= 1440
            return {"open": True, "text": "Open 24 hours" if always else f"Open until {_clock(end)}"}
    for start, end in week[(day - 1) % 7]:      # yesterday's late shift
        if start <= minute + 1440 < end:
            return {"open": True, "text": f"Open until {_clock(end)}"}
    later = [s for s, _ in week[day] if s > minute]
    if later:
        return {"open": False, "text": f"Closed · opens {_clock(min(later))}"}
    return {"open": False, "text": "Closed now"}
