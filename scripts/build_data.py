"""Build data/places.db.xz, the place index the app ships with. Run occasionally, never at request time.

    pip install duckdb && python scripts/build_data.py --work /tmp/nearby-build

Sources (both open data):
  * Overture Maps places + divisions (Meta, Microsoft, Foursquare...), read straight from their public S3 bucket
  * OpenStreetMap opening hours and ATMs, fetched once per metro and matched on by name + distance
"""

import argparse
import difflib
import json
import lzma
import math
import re
import shutil
import sqlite3
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

RELEASE = "2026-12-16.0"
S3 = f"s3://overturemaps-us-west-2/release/{RELEASE}"
MIN_CONFIDENCE = 0.5
# name: (west, east, south, north)
METROS = {
    "hyderabad": (78.2, 78.7, 17.2, 17.65), "bengaluru": (77.4, 77.85, 12.8, 13.2),
    "mumbai": (72.75, 73.15, 18.85, 19.35), "delhi": (76.9, 77.5, 28.35, 28.85),
    "chennai": (80.05, 80.35, 12.8, 13.25), "pune": (73.7, 74.0, 18.4, 18.7),
    "kolkata": (88.2, 88.5, 22.4, 22.75),
}
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter"]

# App category -> regex over Overture's category. First match wins.
APP = [
    ("pharmacy", r"pharmacy|drugstore"),
    ("dentist", r"dental_clinic|general_dentistry|dentist|cosmetic_dentistry|orthodont|endodont|periodont"),
    ("optician", r"eyewear_store|optometry|optician|vision_or_eye|ophthalmolog"),
    ("vet", r"veterinar|pet_store|animal_hospital|pet_grooming|pet_service"),
    ("hospital", r"hospital|doctors_office|outpatient_care|clinic$|emergency_room|urgent_care|pediatric|cardiology|"
                 r"orthopedics|dermatology|obstetrics|ear_nose|neurology|gastroenterology|urology|pulmonology|internal_medicine"),
    ("atm", r"atm"),
    ("bank", r"bank|bank_or_credit_union|credit_union"),
    ("grocery", r".*grocery_store|supermarket|convenience_store|produce_store|hypermarket"),
    ("cafe", r"cafe|coffee_shop|tea_room"),
    ("bakery", r"bakery|dessert_shop|candy_store|cake_shop|patisserie.*"),
    ("restaurant", r".*restaurant|food_court|food_truck_stand|cafeteria|diner"),
    ("fuel", r"gas_station|fuel_station|petrol.*"),
    ("ev_charging", r"ev_charging_station"),
    ("hotel", r"hotel|hostel|lodge|lodging|resort|guest_house|service_apartment|bed_and_breakfast|motel|inn"),
    ("gym", r"gym|fitness_trainer|sport_or_fitness_facility|yoga_studio|pilates_studio"),
    ("salon", r"beauty_salon|hair_salon|barber|nail_salon|spa|day_spa|massage_therapy"),
    ("car_repair", r"automotive_repair|automotive_service|tire_shop|tire_dealer_and_repair|motorcycle_repair|auto_body_shop"),
    ("mobile", r"mobile_phone_store|electronics_store|computer_store|it_service_and_computer_repair|mobile_phone_repair"),
    ("clothes", r".*clothing_store|fashion_boutique|shoe_store|fashion_and_apparel_store|sewing_and_alterations|bridal_shop"),
    ("hardware", r"hardware_store|paint_store|home_improvement_store|plumbing|electrician"),
    ("laundry", r"dry_cleaning|laundromat|laundry.*"),
    ("books", r"bookstore|office_supply_store|printing_service|stationery.*"),
    ("school", r"school|.*(elementary|high|private|public|middle)_school|preschool|college_university|day_care_preschool"),
    ("worship", r".*place_of_worship|.*temple|mosque|church.*"),
    ("park", r"park|playground|garden|botanical_garden|national_park"),
    ("police", r"police_station|police.*"),
    ("parking", r"parking"),
    ("cinema", r"movie_theater|drive_in_theater"),
]
APP_RE = [(k, re.compile(rf"^(?:{r})$")) for k, r in APP]
# Things nobody looks for on foot. Dropping them keeps the file small.
SKIP = re.compile(r"b2b|manufactur|wholesal|supplier|software|advertis|marketing|industrial|real_estate|property_manage|"
                  r"consult|corporate|media_|broadcast|freight|chemical|plastic|metal_|textile|publisher|graphic_design|"
                  r"web_design|information_technology_company|engineering|biotech|research|home_developer|condominium|"
                  r"apartment|telecommunications_company|solar|agricultur|farm|energy|utility|elevator|distributor|"
                  r"pharmaceutical|stock_and|trusts|holding|business|professional_service|religious_organization|"
                  r"^education$|^shopping$|^historic_site$|party_and_event_planning|music_production|movie_television|sport_league|^health_care$|financial_service|commercial|contractor|arch")
# Mis-filed entries: words in the name that contradict the category.
BAD_NAME = {
    "pharmacy": r"hotel|distribut|pvt|ltd|limited|college|school|solutions|hospital|laborator|temple|jewel|textile",
    "fuel": r"gas agenc|gas service|indane|bharat\s?gas|hp gas|glass|corporate|pvt|lpg|hotel",
    "atm": r"manufactur|hotel|school|temple|restaurant",
    "bank": r"hotel|school|blood|temple|restaurant|coaching|power bank",
    "hospital": r"hotel|nutrition|old age|distribut|restaurant|herbalife|school|college|pet |veterin",
    "dentist": r"hotel|college|laborator|equipment", "police": r"hotel|restaurant|academy|security",
    "restaurant": r"hospital|school|temple|bank|pharmacy|pvt|ltd", "cafe": r"internet|cyber|net cafe|pvt|ltd",
    "hotel": r"hospital|school|temple|pg for|restaurant", "grocery": r"hospital|school|hotel|pvt",
    "gym": r"equipment|school|hotel", "school": r"hotel|hospital|restaurant",
    "worship": r"hotel|hospital|school|restaurant|store|marriage|caterers",
}
BAD_RE = {k: re.compile(v, re.I) for k, v in BAD_NAME.items()}


def fetch(work: Path):
    import duckdb
    con = duckdb.connect()
    con.execute("install httpfs;load httpfs;install spatial;load spatial;set s3_region='us-west-2'")
    for m, (w, e, s, n) in METROS.items():
        out = work / f"m_{m}.parquet"
        if not out.exists():
            con.execute(f"""copy (select id, names.primary name, names.common['en'] name_en, st_x(geometry) lon,
                st_y(geometry) lat, confidence, phones[1] phone, websites[1] website, addresses[1].freeform addr,
                addresses[1].locality loc, addresses[1].postcode pin, operating_status st, taxonomy.primary cat,
                brand.names.primary brand from read_parquet('{S3}/theme=places/type=place/*')
                where bbox.xmin between {w} and {e} and bbox.ymin between {s} and {n}) to '{out}'""")
        hours = work / f"h_{m}.json"
        query = f'[out:json][timeout:90];(nwr["opening_hours"]["name"]({s},{w},{n},{e});' \
                f'nwr["amenity"="atm"]({s},{w},{n},{e}););out center tags;'
        for attempt in range(8):
            if hours.exists():
                break
            try:
                req = urllib.request.Request(OVERPASS[attempt % 2], urllib.parse.urlencode({"data": query}).encode(),
                                             {"User-Agent": "NearbyPrototype/0.1"})
                hours.write_text(json.dumps(json.load(urllib.request.urlopen(req, timeout=120))["elements"]))
            except OSError:
                time.sleep(10)
    if not (work / "div.parquet").exists():
        con.execute(f"""copy (select names.primary n, names.common['en'] en, subtype, class, population,
            st_x(geometry) lon, st_y(geometry) lat, region from read_parquet('{S3}/theme=divisions/type=division/*')
            where country='IN') to '{work / "div.parquet"}'""")
    return con


def clean(text, limit=90):
    text = re.sub(r"[^\w\s&'.,()/@+:#-]", "", text or "")          # emoji and decoration
    return re.sub(r"\s+", " ", text).strip(" ,.-")[:limit]


def landmark(r):
    return r["cat"] == "historic_site" and r["confidence"] >= 0.9


def dist_m(a, b, c, d):
    return math.hypot((a - c) * 111_000, (b - d) * 111_000 * math.cos(math.radians(a)))


def norm(name):
    return " ".join(re.findall(r"\w+", name.lower()))


def app_category(cat):
    return next((k for k, r in APP_RE if r.match(cat)), None)


OSM_APP = {("amenity", "pharmacy"): "pharmacy", ("amenity", "hospital"): "hospital", ("amenity", "clinic"): "hospital",
           ("amenity", "doctors"): "hospital", ("amenity", "dentist"): "dentist", ("amenity", "atm"): "atm",
           ("amenity", "bank"): "bank", ("shop", "supermarket"): "grocery", ("shop", "convenience"): "grocery",
           ("amenity", "restaurant"): "restaurant", ("amenity", "fast_food"): "restaurant", ("amenity", "cafe"): "cafe",
           ("shop", "bakery"): "bakery", ("amenity", "fuel"): "fuel", ("amenity", "charging_station"): "ev_charging",
           ("tourism", "hotel"): "hotel", ("leisure", "fitness_centre"): "gym", ("shop", "hairdresser"): "salon",
           ("shop", "beauty"): "salon", ("shop", "car_repair"): "car_repair", ("shop", "clothes"): "clothes",
           ("shop", "shoes"): "clothes", ("shop", "electronics"): "mobile", ("shop", "mobile_phone"): "mobile",
           ("shop", "hardware"): "hardware", ("shop", "laundry"): "laundry", ("shop", "books"): "books",
           ("shop", "optician"): "optician", ("amenity", "place_of_worship"): "worship", ("leisure", "park"): "park",
           ("amenity", "police"): "police", ("amenity", "cinema"): "cinema", ("amenity", "parking"): "parking"}


def load_metro(con, work, metro):
    rows, seen = [], set()
    grid = defaultdict(list)
    stats = Counter()
    q = f"select * from '{work}/m_{metro}.parquet' where confidence>={MIN_CONFIDENCE} and cat is not null order by confidence desc"
    cur = con.execute(q)
    cols = [c[0] for c in cur.description]
    for rec in cur.fetchall():
        r = dict(zip(cols, rec, strict=True))
        name, app = clean(r["name_en"] or r["name"]), app_category(r["cat"])
        if r["st"] and "closed" in r["st"] or len(name) < 3 or (not app and SKIP.search(r["cat"]) and not landmark(r)):
            stats["skipped"] += 1
            continue
        if app == "hospital":    # chains often file their pharmacies and dental chairs under "hospital"
            app = "pharmacy" if re.search(r"pharmac|medical (shop|store)", name, re.I) else \
                "dentist" if re.search(r"\bdental|dentist", name, re.I) else app
        if app in BAD_RE and BAD_RE[app].search(name):
            stats["misfiled"] += 1
            continue
        sig = (norm(name), round(r["lat"], 3), round(r["lon"], 3))
        if sig in seen:
            stats["duplicate"] += 1
            continue
        seen.add(sig)
        addr = ", ".join(dict.fromkeys(p for p in (clean(r["addr"]), clean(r["loc"], 30), clean(r["pin"], 8)) if p))
        phone = re.sub(r"[^\d+]", "", r["phone"] or "") or None
        web = (r["website"] or "").split("?")[0][:120] or None
        if web and re.search(r"facebook\.com|instagram\.com", web):
            web = None
        row = [name, r["cat"], app, round(r["lat"] * 1e5), round(r["lon"] * 1e5), round(r["confidence"] * 100),
               phone, web, addr or None, None, "overture"]
        grid[(round(r["lat"], 3), round(r["lon"], 3))].append(row)
        rows.append(row)
    path = work / f"h_{metro}.json"
    for el in json.loads(path.read_text()) if path.exists() else []:
        t = el["tags"]
        lat, lon = el.get("lat") or el["center"]["lat"], el.get("lon") or el["center"]["lon"]
        app = next((OSM_APP[(k, t[k])] for k in ("amenity", "shop", "tourism", "leisure") if (k, t.get(k)) in OSM_APP), None)
        name = clean(t.get("name:en") or t.get("name") or (f"{t.get('operator') or t.get('brand') or ''} ATM" if app == "atm" else ""))
        hours = (t.get("opening_hours") or "")[:120] or None
        best, score = None, 0.0
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for row in grid.get((round(round(lat, 3) + dy / 1000, 3), round(round(lon, 3) + dx / 1000, 3)), []):
                    if dist_m(lat, lon, row[3] / 1e5, row[4] / 1e5) < 130 and (not app or not row[2] or app == row[2]):
                        s = difflib.SequenceMatcher(None, norm(name), norm(row[0])).ratio()
                        best, score = (row, s) if s > score else (best, score)
        if best and score >= 0.72:
            best[9] = hours or best[9]
            stats["hours matched"] += bool(hours)
        elif app and len(name) >= 3:
            addr = ", ".join(p for p in (t.get("addr:street"), t.get("addr:suburb"), t.get("addr:city")) if p)
            rows.append([name, t.get("cuisine") or t.get("amenity") or t.get("shop") or app, app, round(lat * 1e5),
                         round(lon * 1e5), 80, re.sub(r"[^\d+]", "", t.get("phone", "").split(";")[0]) or None,
                         t.get("website"), clean(addr) or None, hours, "osm"])
            stats["added from OSM"] += 1
    print(metro, len(rows), dict(stats), flush=True)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("data/places.db.xz"))
    a = ap.parse_args()
    a.work.mkdir(parents=True, exist_ok=True)
    con = fetch(a.work)
    tmp = a.work / "places.db"
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.executescript("""create table places(id integer primary key,name,cat,app,lat int,lon int,conf int,phone,web,addr,hours,src);
        create table areas(name,kind,lat int,lon int,region,pop int); create table metros(name,w,e,s,n);
        create table meta(k,v);""")
    for metro in METROS:
        rows = sorted(load_metro(con, a.work, metro), key=lambda r: (r[2] or "~", r[3]))   # sorted rows compress better
        db.executemany("insert into places(name,cat,app,lat,lon,conf,phone,web,addr,hours,src) values(?,?,?,?,?,?,?,?,?,?,?)", rows)
        w, e, s, n = METROS[metro]
        db.execute("insert into metros values(?,?,?,?,?)", (metro, w, e, s, n))
    kinds = con.execute(f"""select coalesce(en,n), case when subtype in ('neighborhood','macrohood','microhood') then 'area'
        when class in ('city','town') then class when class is null then 'town' else 'village' end, lat, lon, region, population
        from '{a.work}/div.parquet' where subtype in ('neighborhood','macrohood','microhood','locality')
        and coalesce(class,'')!='hamlet' and coalesce(en,n) is not null""").fetchall()
    db.executemany("insert into areas values(?,?,?,?,?,?)",
                   [(clean(n, 60), k, round(la * 1e5), round(lo * 1e5), (r or "")[-2:], p) for n, k, la, lo, r, p in kinds])
    db.execute("insert into meta values('release',?)", (RELEASE,))
    db.commit()
    print(db.execute("select app,count(*),sum(hours is not null) from places group by 1 order by 2 desc").fetchall())
    db.execute("vacuum")
    db.close()
    a.out.parent.mkdir(exist_ok=True)
    with tmp.open("rb") as src, lzma.open(a.out, "wb", preset=6) as dst:
        shutil.copyfileobj(src, dst)
    print(f"{tmp.stat().st_size / 1e6:.0f} MB -> {a.out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
