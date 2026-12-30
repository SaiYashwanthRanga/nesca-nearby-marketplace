import pytest

from app.intent import parse_rules


@pytest.mark.parametrize("query,category,keywords,place,radius,only_24_7", [
    ("pharmacies near me", "pharmacy", [], None, 2000, False),
    ("Pharmacy", "pharmacy", [], None, 2000, False),
    ("24 hour pharmacy in Banjara Hills", "pharmacy", [], "Banjara Hills", 2000, True),
    ("biryani within 3 km", "restaurant", ["biryani"], None, 3000, False),
    ("ATM near Charminar", "atm", [], "Charminar", 2000, False),
    ("petrol bunk 500 m", "fuel", [], None, 500, False),
    ("apollo", None, ["apollo"], None, 2000, False),
    ("best coffee nearby", "cafe", ["coffee"], None, 2000, False),
])
def test_rules(query, category, keywords, place, radius, only_24_7):
    i = parse_rules(query)
    assert i.category == category
    assert i.keywords == keywords
    assert i.place == place
    assert i.radius_m == radius
    assert i.only_24_7 is only_24_7


def test_radius_is_clamped():
    assert parse_rules("hospital within 500 km").radius_m == 15000
