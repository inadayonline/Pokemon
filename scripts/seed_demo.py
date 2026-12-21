"""Vult een lege lokale database met demogegevens, zodat je alle schermen meteen kunt bekijken.

Gebruik:
    .venv/bin/python scripts/seed_demo.py            # alleen als er nog geen gebruikers zijn
    .venv/bin/python scripts/seed_demo.py --reset    # gooit data/app.db en data/uploads eerst weg

Alles loopt via de echte code (verificatie, advertenties, afrekenen met de nagebootste betaling,
verzenden, afronden), dus het is meteen een rooktest. De AI-scan staat hierbij uit en er wordt
geen echte betaling gemaakt.

Demo-accounts (alleen lokaal; wachtwoord voor allemaal: DEMO_PASSWORD hieronder):
    beheer     beheerder + moderator
    moderator  moderator (beoordeelt verificaties)
    sanne      verzamelaar en verkoper (ID geverifieerd)
    tim        verzamelaar en koper
"""

from __future__ import annotations

import io
import os
import random
import shutil
import sys
from pathlib import Path

# Vóór het importeren van de app: geen AI, geen netwerk, geen echte betalingen, analyse direct.
os.environ["AI_SCAN"] = "off"
os.environ["ONLINE_REFRESH"] = "0"
os.environ["SYNC_ANALYSIS"] = "1"
os.environ["MOLLIE_API_KEY"] = ""
os.environ["DEV_FAKE_PAYMENTS"] = "1"
os.environ["DEV_ALLOW_FILE_UPLOAD"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

from kaartkluis import config, db, market, verification  # noqa: E402
from kaartkluis.util import item_event, now  # noqa: E402

DEMO_PASSWORD = "kluis-demo-2026"
DEMO_ADDRESS = {"name": "Tim Demo", "street": "Demostraat 1", "postal_code": "1234 AB", "city": "Voorbeeldstad",
                "country": "NL"}
CHECK_ALL = {key: True for key in ("code", "live", "match", "print", "back", "holo", "unique")}

USERS = [
    # gebruikersnaam, rol, ID-status, woonplaats, bio
    ("beheer", "admin", "verified", "Utrecht", "Beheerder van deze demo."),
    ("moderator", "moderator", "none", "Gent", ""),
    ("sanne", "user", "verified", "Amersfoort", "Verzamel sinds Base Set. Vooral holo's en alles met Charizard."),
    ("tim", "user", "none", "Rotterdam", "Bezig met de 151-set compleet te krijgen."),
]


def fake_photo(title: str, code: str, back: bool, seed: int) -> bytes:
    """Maakt een herkenbaar nep-'foto' van een kaart met de controlecode op een briefje ernaast."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (1200, 900), (rnd.randint(150, 210), rnd.randint(140, 200), rnd.randint(120, 180)))
    d = ImageDraw.Draw(img)
    for _ in range(14):  # tafelblad met wat vlekken, zodat elke foto anders is
        x, y, r = rnd.randint(0, 1200), rnd.randint(0, 900), rnd.randint(30, 160)
        d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(rnd.randint(90, 230) for _ in range(3)))
    card = (330, 90, 330 + 450, 90 + 628)
    if back:
        d.rounded_rectangle(card, 22, fill=(32, 74, 168), outline=(20, 40, 110), width=8)
        d.ellipse((430, 280, 680, 530), fill=(225, 70, 60), outline=(250, 250, 250), width=10)
        d.line((430, 405, 680, 405), fill=(250, 250, 250), width=12)
    else:
        d.rounded_rectangle(card, 22, fill=(242, 205, 70), outline=(190, 150, 40), width=10)
        d.rectangle((365, 170, 745, 420), fill=tuple(rnd.randint(60, 220) for _ in range(3)))
        d.text((370, 110), title[:28], fill=(20, 20, 20))
        d.text((370, 650), "Demo-foto · geen echte kaart", fill=(60, 60, 60))
    d.rectangle((850, 600, 1130, 760), fill=(250, 250, 245), outline=(200, 200, 200), width=3)
    d.text((880, 650), f"CODE {code}", fill=(10, 10, 10))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88)
    return buf.getvalue()


def user(conn, name):
    return conn.execute("SELECT * FROM users WHERE username = ?", (name,)).fetchone()


def item_row(conn, item_id):
    return conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()


def add_item(conn, owner, card_id, variant="normal", condition="NM", quantity=1, purchase=None, days_ago=0):
    t = now() - days_ago * 86400
    cur = conn.execute(
        """INSERT INTO items (user_id, card_id, variant, condition, language, quantity, purchase_cents, created_at, updated_at)
           VALUES (?, ?, ?, ?, 'EN', ?, ?, ?, ?)""", (owner["id"], card_id, variant, condition, quantity, purchase, t, t))
    item_event(conn, cur.lastrowid, owner["id"], "Toegevoegd aan de verzameling")
    return cur.lastrowid


def verify(conn, owner, item_id, reviewer=None, level=2, graded=None, seed=1):
    """Doorloopt de echte verificatie: code, foto's indienen, analyse, en (optioneel) goedkeuring."""
    v = verification.start(conn, item_row(conn, item_id), owner["id"], "graded" if graded else "photo")
    card = conn.execute("SELECT name FROM cat.cards c JOIN items i ON i.card_id = c.id WHERE i.id = ?", (item_id,)).fetchone()
    files = {
        "front": (fake_photo(card["name"], v["code"], back=False, seed=seed), "file"),
        "back": (fake_photo(card["name"], v["code"], back=True, seed=seed + 1000), "file"),
    }
    verification.submit(conn, v, files, graded)
    v = verification.get(conn, v["id"])
    if reviewer:
        verification.approve(conn, v, reviewer, level, CHECK_ALL, "Demo: goedgekeurd.")
        conn.commit()
    return v["id"]


def buy(conn, buyer, listing_ids):
    for lid in listing_ids:
        conn.execute("INSERT INTO cart (user_id, listing_id, added_at) VALUES (?, ?, ?)", (buyer["id"], lid, now()))
    conn.commit()
    order_id, _url = market.checkout(conn, buyer, dict(DEMO_ADDRESS), set())
    market.apply_status(conn, market.get_order(conn, order_id), "paid")
    conn.commit()
    return conn.execute("SELECT id FROM shipments WHERE order_id = ?", (order_id,)).fetchone()["id"]


def main() -> None:
    if not config.IS_LOCAL:
        sys.exit("Demodata alleen op een lokale omgeving (PUBLIC_BASE_URL is geen localhost).")
    if "--reset" in sys.argv:
        for suffix in ("", "-wal", "-shm"):
            Path(str(config.APP_DB) + suffix).unlink(missing_ok=True)
        if config.UPLOAD_DIR.exists() and config.DATA_DIR in config.UPLOAD_DIR.parents:
            shutil.rmtree(config.UPLOAD_DIR)
    db.init()
    conn = db.connect()
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        sys.exit("Er staan al gebruikers in de database. Gebruik --reset om opnieuw te beginnen.")
    if not conn.execute("SELECT COUNT(*) FROM cat.cards").fetchone()[0]:
        sys.exit("De kaartcatalogus is leeg. Draai eerst: .venv/bin/python scripts/import_cards.py")

    pw = generate_password_hash(DEMO_PASSWORD)
    for name, role, kyc, city, bio in USERS:
        conn.execute(
            """INSERT INTO users (email, username, password_hash, role, created_at, kyc_status, bio, city)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (f"{name}@kaartkluis.test", name, pw, role, now() - 90 * 86400, kyc, bio, city))
    conn.commit()
    admin, mod, sanne, tim = (user(conn, n) for n in ("beheer", "moderator", "sanne", "tim"))

    # Sanne: een mooie verzameling, deels geverifieerd en te koop.
    charizard = add_item(conn, sanne, "base1-4", "holo", "LP", purchase=18000, days_ago=60)
    blastoise = add_item(conn, sanne, "base1-2", "holo", "NM", purchase=9500, days_ago=50)
    venusaur = add_item(conn, sanne, "base1-15", "holo", "EX", purchase=4000, days_ago=40)
    slab = add_item(conn, sanne, "sv03.5-199", "holo", "MT", purchase=26000, days_ago=30)
    pikachu = add_item(conn, sanne, "base1-58", "normal", "NM", quantity=3, purchase=300, days_ago=45)
    for cid in ("sv03.5-001", "sv03.5-004", "sv03.5-007", "sv03.5-016", "sv03.5-133", "sv03.5-143", "sv03.5-006",
                "sv03.5-151", "base1-16", "base2-1"):
        add_item(conn, sanne, cid, "holo" if cid in ("sv03.5-006", "sv03.5-151", "base1-16", "base2-1") else "normal",
                 days_ago=random.Random(cid).randint(1, 80))
    conn.commit()

    verify(conn, sanne, charizard, reviewer=mod, level=2, seed=11)
    verify(conn, sanne, blastoise, reviewer=mod, level=2, seed=12)
    verify(conn, sanne, slab, reviewer=mod, graded={"company": "PSA", "cert": "90000001", "grade": "10"}, seed=13)
    verify(conn, sanne, venusaur, seed=14)  # blijft in de wachtrij voor de moderator

    sanne = user(conn, "sanne")
    l_charizard = market.create_listing(conn, sanne, item_row(conn, charizard), 34000,
                                        "Base Set holo, unlimited. Lichte witte plekjes op de achterkant.")
    l_blastoise = market.create_listing(conn, sanne, item_row(conn, blastoise), 15900, "Mooi exemplaar, scherp centrum.")
    market.create_listing(conn, sanne, item_row(conn, slab), 42000, "PSA 10, certificaat gekoppeld.")
    l_pikachu = market.create_listing(conn, sanne, item_row(conn, pikachu), 500, "")
    conn.commit()

    # Tim: begint aan 151 en heeft een verlanglijst.
    for cid in ("sv03.5-025", "sv03.5-133", "sv03.5-004", "sv03.5-001"):
        add_item(conn, tim, cid, days_ago=random.Random(cid + "t").randint(1, 20))
    conn.execute("INSERT INTO wishlist (user_id, card_id, max_cents, created_at) VALUES (?, ?, ?, ?)",
                 (tim["id"], "swsh7-215", 180000, now()))
    conn.execute("INSERT INTO wishlist (user_id, card_id, max_cents, created_at) VALUES (?, ?, ?, ?)",
                 (tim["id"], "sv03.5-151", None, now()))
    conn.commit()

    # Verkoop 1: Pikachu, verzonden, ontvangen, beoordeeld (afgerond, uitbetaling klaar).
    sid = buy(conn, tim, [l_pikachu])
    market.ship(conn, market.get_shipment(conn, sid), sanne, "PostNL", "3SDEMO0000001")
    market.confirm_received(conn, market.get_shipment(conn, sid), tim)
    market.rate(conn, market.get_shipment(conn, sid), tim, 5, "Snel verzonden, precies zoals beschreven.")
    conn.commit()
    # Verkoop 2: Blastoise, verzonden; Tim moet de ontvangst nog bevestigen.
    sid = buy(conn, tim, [l_blastoise])
    market.ship(conn, market.get_shipment(conn, sid), sanne, "PostNL", "3SDEMO0000002")
    conn.commit()

    print("Demodata klaar.")
    print("  Accounts: beheer, moderator, sanne, tim (wachtwoord: zie DEMO_PASSWORD in scripts/seed_demo.py)")
    print(f"  Charizard (#{l_charizard}) gaat bij verkoop via het controlecentrum; Venusaur wacht op een moderator.")
    conn.close()


if __name__ == "__main__":
    main()
