"""Tests voor KaartKluis: pagina's, accounts, verificatie, regels, afrekenen met nagebootste Mollie,
controlecentrum, eigendomsoverdracht, geschillen en toegangscontrole.

Draait op een tijdelijke database met een minicatalogus: geen netwerk, geen echte sleutels.
    .venv/bin/python tests/test_app.py
"""
import io
import json
import os
import re
import sqlite3
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ.update({
    "DATA_DIR": tmp, "PUBLIC_BASE_URL": "http://localhost:4330", "MOLLIE_API_KEY": "test_dummy",
    "AI_SCAN": "off", "ONLINE_REFRESH": "0", "SYNC_ANALYSIS": "1", "PSA_API_TOKEN": "", "SECRET_KEY": "test",
})
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image, ImageDraw  # noqa: E402

from kaartkluis import db, payments  # noqa: E402
from kaartkluis.app import create_app  # noqa: E402
from kaartkluis.security import limiter  # noqa: E402

# ---------------------------------------------------------------- minicatalogus

CARDS = [
    # id, nummer, naam, zeldzaamheid, varianten, prijzen, prijs
    ("base1-2", "2", "Blastoise", "Rare", {"holo": True, "normal": False}, {"holo": 166.19, "default": 166.19}, 166.19),
    ("base1-4", "4", "Charizard", "Rare", {"holo": True, "normal": False}, {"holo": 353.04, "default": 353.04}, 353.04),
    ("base1-15", "15", "Venusaur", "Rare", {"holo": True, "normal": False}, {"holo": 80.45, "default": 80.45}, 80.45),
    ("base1-58", "58", "Pikachu", "Common", {"normal": True}, {"normal": 6.08, "default": 6.08}, 6.08),
]
db.init()
cat = sqlite3.connect(os.path.join(tmp, "catalog.db"))
cat.execute("""INSERT INTO sets (id, name, serie_id, serie_name, release_date, total, official, logo, abbreviation,
               legal_standard, legal_expanded, imported_at) VALUES ('base1', 'Base Set', 'base', 'Base', '1999-01-09',
               102, 102, NULL, 'BS', 0, 0, 0)""")
for cid, num, name, rarity, variants, prices, eur in CARDS:
    cat.execute(
        """INSERT INTO cards (id, set_id, local_id, sort_num, name, category, rarity, hp, types, stage, illustrator,
                              dex_ids, image, variants, prices, price_eur, price_updated, data, detail_loaded, updated_at)
           VALUES (?, 'base1', ?, ?, ?, 'Pokemon', ?, 60, '["Fire"]', 'Basic', 'Testillustrator', '[]',
                   'https://assets.tcgdex.net/en/base/base1/' || ?, ?, ?, ?, 0, '{}', 1, 0)""",
        (cid, num, int(num), name, rarity, num, json.dumps(variants), json.dumps(prices), eur))
    cat.execute("INSERT INTO cards_fts (card_id, name, set_name, illustrator, rarity, local_id) VALUES (?, ?, 'Base Set', 'Testillustrator', ?, ?)",
                (cid, name, rarity, num))
cat.execute("INSERT INTO price_history (card_id, day, eur) VALUES ('base1-4', '2026-11-01', 340.0), ('base1-4', '2026-12-01', 353.04)")
cat.commit()
cat.close()

# ---------------------------------------------------------------- nagebootste Mollie

calls = []
mollie_status = {}
counter = {"n": 0}


def fake_mollie(method, path, payload=None):
    calls.append((method, path, payload))
    if method == "POST" and path == "/payments":
        counter["n"] += 1
        pid = f"tr_TEST{counter['n']}"
        mollie_status[pid] = "open"
        return {"id": pid, "status": "open", "_links": {"checkout": {"href": f"https://www.mollie.com/checkout/{pid}"}}}
    if method == "POST" and path.endswith("/refunds"):
        return {"id": "re_TEST1", "status": "queued"}
    return {"id": path.rsplit("/", 1)[1], "status": mollie_status.get(path.rsplit("/", 1)[1], "open")}


payments.mollie = fake_mollie
app = create_app()
app.config["TESTING"] = True
ok = fail = 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  ✓ {name}")
    else:
        fail += 1
        print(f"  ✗ {name} {extra}")


def q(sql, *params):
    conn = db.connect()
    try:
        return conn.execute(sql, params).fetchone()
    finally:
        conn.close()


def token(client):
    for url in ("/account", "/inloggen"):
        r = client.get(url)
        match = r.status_code == 200 and re.search(r'name="csrf_token" value="([^"]+)"', r.get_data(as_text=True))
        if match:
            return match.group(1)
    raise AssertionError("geen CSRF-token gevonden")


def post(client, url, data=None, **kw):
    data = dict(data or {})
    data.setdefault("csrf_token", token(client))
    return client.post(url, data=data, **kw)


def register(name):
    client = app.test_client()
    r = post(client, "/registreren", {"email": f"{name}@voorbeeld.test", "username": name, "password": "geheim-wachtwoord",
                                      "password2": "geheim-wachtwoord", "age": "on", "terms": "on"})
    return client, r


def photo(seed, text="KAART"):
    img = Image.new("RGB", (800, 1000), (seed * 40 % 255, seed * 90 % 255, seed * 20 % 255))
    d = ImageDraw.Draw(img)
    for i in range(12):
        x = (seed * 97 + i * 131) % 800
        y = (seed * 53 + i * 211) % 1000
        d.ellipse((x - 60, y - 60, x + 60, y + 60), fill=((i * 30 + seed * 7) % 255, (i * 70) % 255, (seed * 13) % 255))
    d.text((50, 50), text, fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


def submit_verification(client, vid, front, back, extra=None):
    data = {"front": (io.BytesIO(front), "front.jpg"), "back": (io.BytesIO(back), "back.jpg"),
            "front_source": "file", "back_source": "file", **(extra or {})}
    return client.post(f"/verificatie/{vid}/indienen", data=data, headers={"X-CSRF-Token": token(client)},
                       content_type="multipart/form-data")


CHECKS = {f"check_{k}": "on" for k in ("code", "live", "match", "print", "back", "holo", "unique")}


def add_card(client, card_id, **extra):
    return post(client, "/verzameling/toevoegen", {"card_id": card_id, "variant": extra.get("variant", "holo"),
                                                  "condition": "NM", "language": "EN", "quantity": extra.get("quantity", 1)})


def latest_item(user, card_id):
    return q("SELECT * FROM items WHERE user_id = ? AND card_id = ? AND quantity > 0 ORDER BY id DESC", user, card_id)


# ---------------------------------------------------------------- publieke pagina's

print("Publieke pagina's")
anon = app.test_client()
for url in ("/", "/kaarten", "/kaarten?q=charizard", "/kaarten?q=4/102", "/sets", "/sets/base1", "/kaart/base1-4",
            "/markt", "/hoe-het-werkt", "/voorwaarden", "/privacy", "/registreren", "/inloggen", "/gezondheid"):
    r = anon.get(url)
    check(f"{url} → 200", r.status_code == 200, r.status_code)
check("zoeken op naam vindt Charizard", "Charizard" in anon.get("/kaarten?q=charizard").get_data(as_text=True))
check("zoeken op nummer 4/102 vindt Charizard", "/kaart/base1-4" in anon.get("/kaarten?q=4/102").get_data(as_text=True))
check("suggesties-API", anon.get("/api/zoek?q=char").json["results"][0]["id"] == "base1-4")
check("onbekende kaart → 404", anon.get("/kaart/bestaatniet").status_code == 404)
check("prijsgrafiek op kaartpagina", 'data-chart=' in anon.get("/kaart/base1-4").get_data(as_text=True))
h = anon.get("/").headers
check("beveiligingsheaders", h.get("X-Content-Type-Options") == "nosniff" and "script-src 'self'" in h.get("Content-Security-Policy", ""))
check("verzameling vraagt om inloggen", anon.get("/verzameling").status_code == 302)
check("API zonder login → 401 JSON", anon.post("/api/scan").status_code in (400, 401))

# ---------------------------------------------------------------- accounts

print("Accounts")
r = anon.post("/registreren", data={"email": "x@voorbeeld.test", "username": "xx_x", "password": "a" * 12, "password2": "a" * 12,
                                    "age": "on", "terms": "on"})
check("POST zonder CSRF-token → 400", r.status_code == 400)
admin, r = register("beheerder")
check("eerste account wordt beheerder", q("SELECT role FROM users WHERE username = 'beheerder'")["role"] == "admin")
seller, _ = register("verkoper")
buyer, _ = register("koper")
other, _ = register("ander")
check("tweede account is gewone gebruiker", q("SELECT role FROM users WHERE username = 'verkoper'")["role"] == "user")
_, r = register("verkoper")
check("dubbele gebruikersnaam geweigerd", r.status_code == 400)
c = app.test_client()
r = post(c, "/inloggen", {"ident": "verkoper", "password": "fout-wachtwoord"})
check("verkeerd wachtwoord → 401", r.status_code == 401)
r = post(c, "/inloggen", {"ident": "VERKOPER@voorbeeld.test", "password": "geheim-wachtwoord"})
check("inloggen met e-mail (hoofdletterongevoelig)", r.status_code == 302)
check("uitloggen", post(c, "/uitloggen").status_code == 302 and c.get("/verzameling").status_code == 302)
SELLER = q("SELECT id FROM users WHERE username = 'verkoper'")["id"]
BUYER = q("SELECT id FROM users WHERE username = 'koper'")["id"]
OTHER = q("SELECT id FROM users WHERE username = 'ander'")["id"]

# ---------------------------------------------------------------- verzameling

print("Verzameling")
add_card(seller, "base1-4")
add_card(seller, "base1-58", variant="normal", quantity=3)
add_card(seller, "base1-58", variant="normal", quantity=2)
add_card(seller, "base1-2")
add_card(seller, "base1-15")
check("gelijke kaarten worden opgeteld", latest_item(SELLER, "base1-58")["quantity"] == 5)
check("onbekende kaart niet toegevoegd", add_card(seller, "nep-1").status_code == 302 and not latest_item(SELLER, "nep-1"))
page = seller.get("/verzameling").get_data(as_text=True)
check("overzicht toont waarde", "Charizard" in page and "€" in page)
check("waardemoment opgeslagen", q("SELECT COUNT(*) AS n FROM value_snapshots WHERE user_id = ?", SELLER)["n"] == 1)
r = post(seller, "/verzameling/import", {"text": "set;nummer;aantal;staat\nbase1;15;1;LP\nbase1;999;1;NM\n"})
check("CSV-import: 1 toegevoegd, 1 fout", "1 kaarten toegevoegd" in r.get_data(as_text=True) and "Regel 3" in r.get_data(as_text=True))
check("CSV-export", "base1-4" in seller.get("/verzameling/export.csv").get_data(as_text=True))
charizard = latest_item(SELLER, "base1-4")
check("ander kan item niet zien", other.get(f"/item/{charizard['id']}").status_code == 404)
check("eigenaar kan item zien", seller.get(f"/item/{charizard['id']}").status_code == 200)

# ---------------------------------------------------------------- regels voor verkopen

print("Verkoopregels")
pika = latest_item(SELLER, "base1-58")
r = post(seller, f"/markt/verkoop/{pika['id']}", {"price": "5,00"})
check("Pikachu €5 zonder verificatie mag", r.status_code == 302)
check("bij aantal 5 wordt er één apart gezet", q("SELECT quantity FROM items WHERE id = ?", pika["id"])["quantity"] == 4
      and latest_item(SELLER, "base1-58")["quantity"] == 1
      and q("SELECT COUNT(*) AS n FROM items WHERE user_id = ? AND card_id = 'base1-58'", SELLER)["n"] == 2)
r = post(seller, f"/markt/verkoop/{charizard['id']}", {"price": "340"})
check("Charizard €340 op niveau 0 geweigerd", r.status_code == 400 and "niveau 2" in r.get_data(as_text=True))

# ---------------------------------------------------------------- verificatie

print("Verificatie")
r = post(seller, f"/item/{charizard['id']}/verifieer/photo")
vid = int(r.headers["Location"].rsplit("/", 1)[1])
v = q("SELECT * FROM verifications WHERE id = ?", vid)
check("code aangemaakt", v["status"] == "draft" and len(v["code"]) == 4)
check("code staat op de pagina", v["code"] in seller.get(f"/verificatie/{vid}").get_data(as_text=True))
check("ander kan de verificatie niet openen", other.get(f"/verificatie/{vid}").status_code == 404)
r = seller.post(f"/verificatie/{vid}/indienen", data={"front": (io.BytesIO(photo(1)), "f.jpg"), "csrf_token": "fout"},
                content_type="multipart/form-data")
check("indienen met verkeerd token → 400", r.status_code == 400)
r = submit_verification(seller, vid, photo(1), photo(2))
check("indienen gelukt", r.status_code == 200 and r.json.get("ok"), r.get_data(as_text=True)[:200])
v = q("SELECT * FROM verifications WHERE id = ?", vid)
flags = json.loads(v["flags"])
check("analyse klaar → wacht op moderator", v["status"] == "pending")
check("signaal: bestanden i.p.v. camera", any(f["code"] == "gallery" for f in flags))
check("EXIF weg: opgeslagen als JPEG", q("SELECT mime FROM media WHERE verification_id = ? AND kind = 'front'", vid)["mime"] == "image/jpeg")
front_id = q("SELECT id FROM media WHERE verification_id = ? AND kind = 'front'", vid)["id"]
check("foto vóór goedkeuring niet openbaar", anon.get(f"/media/{front_id}").status_code == 404)
check("eigenaar ziet eigen foto", seller.get(f"/media/{front_id}").status_code == 200)
check("gewone gebruiker kan niet in beheer", seller.get("/beheer/").status_code == 403)
check("beheer ziet de wachtrij", "Charizard" in admin.get("/beheer/verificaties").get_data(as_text=True))
check("beoordelingspagina", admin.get(f"/beheer/verificaties/{vid}").status_code == 200)
r = post(admin, f"/beheer/verificaties/{vid}", {"decision": "approve", "level": "2", "check_code": "on", "check_match": "on"})
check("niveau 2 zonder volledige checklist geweigerd", q("SELECT status FROM verifications WHERE id = ?", vid)["status"] == "pending")
r = post(admin, f"/beheer/verificaties/{vid}", {"decision": "approve", "level": "2", **CHECKS})
check("goedgekeurd op niveau 2", latest_item(SELLER, "base1-4")["level"] == 2)
check("foto na goedkeuring zichtbaar in vitrine", anon.get(f"/media/{front_id}").status_code == 200)

# Hergebruikte foto bij een andere gebruiker
add_card(other, "base1-4")
oc = latest_item(OTHER, "base1-4")
r = post(other, f"/item/{oc['id']}/verifieer/photo")
ovid = int(r.headers["Location"].rsplit("/", 1)[1])
submit_verification(other, ovid, photo(1), photo(3))
oflags = json.loads(q("SELECT flags FROM verifications WHERE id = ?", ovid)["flags"])
check("zelfde foto als andere gebruiker → rood signaal", any(f["code"] == "duplicate_exact" and f["level"] == "danger" for f in oflags), oflags)
r = post(admin, f"/beheer/verificaties/{ovid}", {"decision": "reject", "note": "", "fake": "on"})
check("afwijzen zonder toelichting geweigerd", q("SELECT status FROM verifications WHERE id = ?", ovid)["status"] == "pending")
post(admin, f"/beheer/verificaties/{ovid}", {"decision": "reject", "note": "Foto van iemand anders.", "fake": "on"})
check("afgewezen en gelogd", q("SELECT status FROM verifications WHERE id = ?", ovid)["status"] == "rejected"
      and q("SELECT COUNT(*) AS n FROM audit_log WHERE action LIKE 'verificatie.%'")["n"] >= 2)

# Gegradeerde kaart: certificaat is uniek
blast = latest_item(SELLER, "base1-2")
r = post(seller, f"/item/{blast['id']}/verifieer/graded")
gvid = int(r.headers["Location"].rsplit("/", 1)[1])
r = submit_verification(seller, gvid, photo(4), photo(5), {"company": "PSA", "cert": "12", "grade": "9"})
check("te kort certificaatnummer geweigerd", r.status_code == 400)
r = submit_verification(seller, gvid, photo(4), photo(5), {"company": "PSA", "cert": "12345678", "grade": "9"})
check("gegradeerd ingediend", r.status_code == 200)
post(admin, f"/beheer/verificaties/{gvid}", {"decision": "approve", "level": "3"})
check("gegradeerd → niveau 3 en certificaat geregistreerd", latest_item(SELLER, "base1-2")["level"] == 3
      and q("SELECT user_id FROM cert_registry WHERE company = 'PSA' AND number = '12345678'")["user_id"] == SELLER)
add_card(other, "base1-2")
ob = latest_item(OTHER, "base1-2")
r = post(other, f"/item/{ob['id']}/verifieer/graded")
ogvid = int(r.headers["Location"].rsplit("/", 1)[1])
submit_verification(other, ogvid, photo(6), photo(7), {"company": "PSA", "cert": "12345678", "grade": "9"})
check("zelfde certificaat elders → rood signaal", any(f["code"] == "cert_taken" for f in json.loads(q("SELECT flags FROM verifications WHERE id = ?", ogvid)["flags"])))
post(admin, f"/beheer/verificaties/{ogvid}", {"decision": "approve", "level": "3"})
check("goedkeuren zonder overdracht geweigerd", q("SELECT status FROM verifications WHERE id = ?", ogvid)["status"] == "pending")

# ---------------------------------------------------------------- ID-check en advertentie met controlecentrum

print("ID-check en advertenties")
r = post(seller, f"/markt/verkoop/{charizard['id']}", {"price": "340"})
check("vanaf €100 is ID-verificatie nodig", r.status_code == 400 and "identiteit" in r.get_data(as_text=True))
post(seller, "/account", {"action": "kyc"})
check("ID-aanvraag in behandeling", q("SELECT kyc_status FROM users WHERE id = ?", SELLER)["kyc_status"] == "pending")
post(admin, f"/beheer/gebruikers/{SELLER}", {"action": "kyc_verified"})
r = post(seller, f"/markt/verkoop/{charizard['id']}", {"price": "340,00", "description": "Mooi"})
check("Charizard €340 te koop gezet", r.status_code == 302)
L_CHAR = q("SELECT id FROM listings WHERE item_id = ? AND status = 'active'", charizard["id"])["id"]
L_PIKA = q("SELECT l.id FROM listings l JOIN items i ON i.id = l.item_id WHERE i.card_id = 'base1-58' AND l.status = 'active'")["id"]
check("advertentiepagina meldt controlecentrum", "controlecentrum" in anon.get(f"/advertentie/{L_CHAR}").get_data(as_text=True))
check("nogmaals te koop zetten geweigerd", post(seller, f"/markt/verkoop/{charizard['id']}", {"price": "340"}).status_code == 400)
check("eigen kaart kopen geweigerd", post(seller, f"/winkelwagen/{L_CHAR}").status_code == 302
      and not q("SELECT 1 AS x FROM cart WHERE user_id = ? AND listing_id = ?", SELLER, L_CHAR))

# ---------------------------------------------------------------- afrekenen en betalen

print("Afrekenen (Mollie nagebootst)")
ADDRESS = {"name": "Kim Koper", "street": "Teststraat 1", "postal_code": "1234ab", "city": "Utrecht", "country": "NL", "terms": "on"}
post(buyer, f"/winkelwagen/{L_CHAR}")
page = buyer.get("/winkelwagen").get_data(as_text=True)
check("winkelwagen: controlecentrum verplicht", "Via controlecentrum" in page)
r = post(buyer, "/afrekenen", {**ADDRESS, "terms": ""})
check("zonder akkoord geen bestelling", r.status_code == 400 and not q("SELECT 1 AS x FROM orders"))
r = post(buyer, "/afrekenen", {**ADDRESS, "postal_code": "12"})
check("ongeldige postcode geweigerd", r.status_code == 400)
calls.clear()
r = post(buyer, "/afrekenen", ADDRESS)
check("doorgestuurd naar Mollie", r.status_code == 302 and r.headers["Location"].startswith("https://www.mollie.com/"))
order = q("SELECT * FROM orders ORDER BY created_at DESC")
check("bedrag: kaart + verzekerd + controle", order["total_cents"] == 34000 + 995 + 1495, order["total_cents"])
check("Mollie-bedrag als tekst met 2 decimalen", calls[0][2]["amount"] == {"currency": "EUR", "value": "364.90"}, calls[0][2])
check("geen persoonsgegevens naar Mollie", "Kim" not in json.dumps(calls[0][2]) and "Teststraat" not in json.dumps(calls[0][2]))
check("kaart gereserveerd", q("SELECT status FROM listings WHERE id = ?", L_CHAR)["status"] == "reserved")
check("gereserveerde kaart niet in andermans wagen", post(other, f"/winkelwagen/{L_CHAR}").status_code == 302
      and not q("SELECT 1 AS x FROM cart WHERE user_id = ? AND listing_id = ?", OTHER, L_CHAR))
check("bestelpagina voor de koper", buyer.get(f"/bestelling/{order['id']}").status_code == 200)
check("bestelpagina niet voor anderen", other.get(f"/bestelling/{order['id']}").status_code == 404)
check("webhook: ongeldig id → 200 zonder actie", anon.post("/api/mollie/webhook", data={"id": "drop table"}).status_code == 200)
mollie_status[order["payment_id"]] = "paid"
check("webhook zonder CSRF → 200", anon.post("/api/mollie/webhook", data={"id": order["payment_id"]}).status_code == 200)
check("betaald", q("SELECT status FROM orders WHERE id = ?", order["id"])["status"] == "paid")
check("advertentie verkocht", q("SELECT status FROM listings WHERE id = ?", L_CHAR)["status"] == "sold")
ship = q("SELECT * FROM shipments WHERE order_id = ?", order["id"])
check("zending: via controlecentrum, te verzenden", ship["status"] == "to_ship" and ship["via_hub"] == 1)
check("uitbetaling = prijs + verzending − 5%", ship["payout_cents"] == 34000 + 995 - 1700, ship["payout_cents"])

# ---------------------------------------------------------------- verzenden, controlecentrum, afronden

print("Verzenden en controlecentrum")
check("koper kan niet 'verzonden' melden", post(buyer, f"/zending/{ship['id']}/verzonden", {"carrier": "PostNL", "tracking": "3S12345"}).status_code == 302
      and q("SELECT status FROM shipments WHERE id = ?", ship["id"])["status"] == "to_ship")
check("verkoper ziet adres van controlecentrum", "controlecentrum" in seller.get("/verkopen").get_data(as_text=True))
post(seller, f"/zending/{ship['id']}/verzonden", {"carrier": "PostNL", "tracking": "3SABCD123"})
check("onderweg naar controlecentrum", q("SELECT status FROM shipments WHERE id = ?", ship["id"])["status"] == "shipped_to_hub")
post(admin, f"/beheer/controlecentrum/{ship['id']}", {"action": "receive"})
check("binnen in controlecentrum", q("SELECT status FROM shipments WHERE id = ?", ship["id"])["status"] == "at_hub")
post(admin, f"/beheer/controlecentrum/{ship['id']}", {"action": "approve", "note": "Echt.", "tracking": ""})
check("doorsturen zonder track & trace geweigerd", q("SELECT status FROM shipments WHERE id = ?", ship["id"])["status"] == "at_hub")
post(admin, f"/beheer/controlecentrum/{ship['id']}", {"action": "approve", "note": "Echt, mooi exemplaar.", "tracking": "3SHUB0001"})
check("goedgekeurd → onderweg naar koper en niveau 4", q("SELECT status FROM shipments WHERE id = ?", ship["id"])["status"] == "shipped"
      and q("SELECT level FROM items WHERE id = ?", charizard["id"])["level"] == 4)
post(buyer, f"/zending/{ship['id']}/ontvangen")
item = q("SELECT * FROM items WHERE id = ?", charizard["id"])
check("afgerond: kaart is nu van de koper", item["user_id"] == BUYER and item["purchase_cents"] == 34000)
check("herkomst reist mee", q("SELECT COUNT(*) AS n FROM item_events WHERE item_id = ?", charizard["id"])["n"] >= 5)
check("uitbetaling klaar", q("SELECT payout_status FROM shipments WHERE id = ?", ship["id"])["payout_status"] == "pending")
post(buyer, f"/zending/{ship['id']}/beoordeling", {"stars": "5", "comment": "Top"})
check("beoordeling opgeslagen", q("SELECT stars FROM ratings WHERE shipment_id = ?", ship["id"])["stars"] == 5)
check("dubbel beoordelen geweigerd", post(buyer, f"/zending/{ship['id']}/beoordeling", {"stars": "1"}).status_code == 302
      and q("SELECT stars FROM ratings WHERE shipment_id = ?", ship["id"])["stars"] == 5)
post(admin, f"/beheer/uitbetalingen/{ship['id']}")
check("uitbetaald", q("SELECT payout_status FROM shipments WHERE id = ?", ship["id"])["payout_status"] == "paid")

# ---------------------------------------------------------------- geschil met terugbetaling

print("Geschil")
post(buyer, f"/winkelwagen/{L_PIKA}")
post(buyer, "/afrekenen", ADDRESS)
o2 = q("SELECT * FROM orders ORDER BY created_at DESC, rowid DESC")
mollie_status[o2["payment_id"]] = "paid"
anon.post("/api/mollie/webhook", data={"id": o2["payment_id"]})
s2 = q("SELECT * FROM shipments WHERE order_id = ?", o2["id"])
check("Pikachu betaald, gewone verzending", s2["status"] == "to_ship" and s2["via_hub"] == 0 and s2["shipping_cents"] == 495)
post(seller, f"/zending/{s2['id']}/verzonden", {"carrier": "PostNL", "tracking": "3SPIKA001"})
post(buyer, f"/zending/{s2['id']}/geschil", {"reason": "suspected_fake", "message": "Kort"})
check("geschil zonder uitleg geweigerd", q("SELECT status FROM shipments WHERE id = ?", s2["id"])["status"] == "shipped")
post(buyer, f"/zending/{s2['id']}/geschil", {"reason": "suspected_fake", "message": "Het lettertype klopt niet en de achterkant is paars."})
check("geschil geopend", q("SELECT status FROM shipments WHERE id = ?", s2["id"])["status"] == "disputed")
check("ontvangen bevestigen tijdens geschil kan niet", post(buyer, f"/zending/{s2['id']}/ontvangen").status_code == 302
      and q("SELECT status FROM shipments WHERE id = ?", s2["id"])["status"] == "disputed")
d = q("SELECT id FROM disputes WHERE shipment_id = ?", s2["id"])
calls.clear()
post(admin, f"/beheer/geschillen/{d['id']}", {"decision": "refund", "note": "Namaak bevestigd op foto's."})
check("terugbetaald via Mollie", q("SELECT status FROM shipments WHERE id = ?", s2["id"])["status"] == "refunded"
      and any(p.endswith("/refunds") for _, p, _ in calls))
check("terugbetaald bedrag = kaart + verzending", calls and calls[-1][2]["amount"]["value"] == "9.95", calls[-1:] and calls[-1][2])

# ---------------------------------------------------------------- geannuleerde betaling geeft kaart vrij

print("Geannuleerde betaling")
add_card(seller, "base1-15")
ven = latest_item(SELLER, "base1-15")
post(seller, f"/markt/verkoop/{ven['id']}", {"price": "15"})
L_VEN = q("SELECT id FROM listings WHERE item_id = ? AND status = 'active'", ven["id"])["id"]
post(other, f"/winkelwagen/{L_VEN}")
post(other, "/afrekenen", ADDRESS)
o3 = q("SELECT * FROM orders WHERE buyer_id = ? ORDER BY created_at DESC", OTHER)
check("gereserveerd tijdens betalen", q("SELECT status FROM listings WHERE id = ?", L_VEN)["status"] == "reserved")
mollie_status[o3["payment_id"]] = "canceled"
other.get(f"/bestelling/{o3['id']}")
check("geannuleerd → weer te koop", q("SELECT status FROM listings WHERE id = ?", L_VEN)["status"] == "active"
      and q("SELECT status FROM orders WHERE id = ?", o3["id"])["status"] == "canceled")

# ---------------------------------------------------------------- beheerpagina's en blokkeren

print("Beheer")
for url in ("/beheer/", "/beheer/verificaties?status=alle", "/beheer/controlecentrum", "/beheer/geschillen", "/beheer/uitbetalingen",
            "/beheer/bestellingen", "/beheer/gebruikers", "/beheer/meldingen", "/beheer/logboek"):
    r = admin.get(url)
    check(f"{url} → 200", r.status_code == 200, r.status_code)
for url in ("/aankopen", "/verkopen", "/meldingen", "/verlanglijst", "/verzameling/sets", "/verzameling/scan", "/account",
            f"/u/verkoper", "/winkelwagen"):
    r = buyer.get(url)
    check(f"{url} → 200", r.status_code == 200, r.status_code)
check("scan zonder AI → 503", buyer.post("/api/scan", data={"photo": (io.BytesIO(photo(9)), "x.jpg")}, headers={"X-CSRF-Token": token(buyer)},
                                         content_type="multipart/form-data").status_code == 503)
post(admin, f"/beheer/gebruikers/{OTHER}", {"action": "ban"})
check("geblokkeerd: advertenties ingetrokken", q("SELECT COUNT(*) AS n FROM listings WHERE seller_id = ? AND status = 'active'", OTHER)["n"] == 0)
check("geblokkeerd: uitgelogd", other.get("/verzameling").status_code == 302)
check("beheerder kan zichzelf niet blokkeren", post(admin, f"/beheer/gebruikers/{q('SELECT id FROM users WHERE username = ?', 'beheerder')['id']}", {"action": "ban"}).status_code == 302
      and not q("SELECT banned FROM users WHERE username = 'beheerder'")["banned"])

limiter.reset()
print(f"\n{ok} geslaagd, {fail} mislukt")
sys.exit(1 if fail else 0)
