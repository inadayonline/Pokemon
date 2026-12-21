"""Marktplaats: advertenties, winkelwagen, afrekenen, verzending, controlecentrum, geschillen en uitbetaling.

Geldstroom (lokaal nagebootst, live via Mollie Connect):
  koper betaalt  kaartprijs + verzendkosten (+ controle)  ->  geld staat vast tot de koper de kaart ontvangt
  verkoper krijgt kaartprijs + verzendkosten - commissie   ->  na 'ontvangen' of automatisch na 14 dagen
"""

from __future__ import annotations

import json
import secrets
import time

from . import config, payments
from .util import audit, item_event, money, notify, notify_staff, now
from .verification import split_off_one

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
FINAL_ORDER = {"paid", "canceled", "expired", "failed", "error"}
CLOSED_SHIPMENT = ("completed", "refunded", "canceled", "rejected_fake")

ORDER_LABELS = {
    "created": "Aangemaakt", "open": "Wacht op betaling", "pending": "Betaling wordt verwerkt",
    "authorized": "Geautoriseerd", "paid": "Betaald", "canceled": "Geannuleerd", "expired": "Verlopen",
    "failed": "Mislukt", "error": "Fout",
}
SHIPMENT_LABELS = {
    "awaiting_payment": "Wacht op betaling", "to_ship": "Te verzenden",
    "shipped_to_hub": "Onderweg naar controlecentrum", "at_hub": "In controle", "shipped": "Onderweg naar koper",
    "completed": "Afgerond", "disputed": "Geschil", "refunded": "Terugbetaald", "canceled": "Geannuleerd",
    "rejected_fake": "Afgekeurd bij controle", "on_hold": "In de wacht",
}
PAYOUT_LABELS = {"none": "–", "pending": "Klaar voor uitbetaling", "paid": "Uitbetaald", "withheld": "Ingehouden"}
DISPUTE_REASONS = {
    "not_received": "Niet ontvangen",
    "not_as_described": "Niet zoals beschreven (staat, variant, taal)",
    "suspected_fake": "Vermoedelijk namaak",
}


class MarketError(ValueError):
    """Melding is veilig om aan de gebruiker te tonen."""


# ---------------------------------------------------------------- regels

def min_level(price_cents: int) -> int:
    for limit, level in config.LISTING_RULES:
        if limit is None or price_cents <= limit:
            return level
    return config.LISTING_RULES[-1][1]


def hub_required(price_cents: int, level: int) -> bool:
    return price_cents >= config.HUB_REQUIRED_FROM_CENTS and level < 3


def hub_optional(price_cents: int) -> bool:
    return price_cents >= config.HUB_OPTIONAL_FROM_CENTS


def in_open_sale(conn, item_id: int) -> bool:
    marks = ",".join("?" * len(CLOSED_SHIPMENT))
    return conn.execute(
        f"""SELECT 1 FROM order_lines ol JOIN shipments s ON s.id = ol.shipment_id
            WHERE ol.item_id = ? AND s.status NOT IN ({marks})""", (item_id, *CLOSED_SHIPMENT)).fetchone() is not None


def open_listing(conn, item_id: int):
    return conn.execute("SELECT * FROM listings WHERE item_id = ? AND status IN ('active', 'reserved')",
                        (item_id,)).fetchone()


def listing_errors(conn, user, item, price_cents) -> list[str]:
    errors = []
    if item["user_id"] != user["id"]:
        errors.append("Dit is niet jouw kaart.")
    if price_cents is None or price_cents < 50:
        errors.append("Vraag minimaal € 0,50.")
    elif price_cents > config.MAX_LISTING_CENTS:
        errors.append(f"De maximale prijs is {money(config.MAX_LISTING_CENTS)}.")
    if open_listing(conn, item["id"]):
        errors.append("Deze kaart staat al te koop.")
    if in_open_sale(conn, item["id"]):
        errors.append("Deze kaart is verkocht en wordt nog afgehandeld.")
    if price_cents and price_cents >= 50:
        need = min_level(price_cents)
        if item["level"] < need:
            errors.append(
                f"Voor {money(price_cents)} moet de kaart minimaal niveau {need} hebben "
                f"({config.LEVELS[need]['name']}). Verifieer hem eerst."
            )
        if price_cents >= config.KYC_REQUIRED_FROM_CENTS and user["kyc_status"] != "verified":
            errors.append(f"Vanaf {money(config.KYC_REQUIRED_FROM_CENTS)} per kaart moet je eerst je identiteit "
                          "laten verifiëren (zie Account).")
    return errors


# ---------------------------------------------------------------- advertenties

def create_listing(conn, user, item, price_cents: int, description: str) -> int:
    if item["quantity"] > 1:
        item_id = split_off_one(conn, item)
        item = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    errors = listing_errors(conn, user, item, price_cents)
    if errors:
        conn.rollback()
        raise MarketError(" ".join(errors))
    t = now()
    cur = conn.execute(
        """INSERT INTO listings (item_id, seller_id, price_cents, description, status, created_at, updated_at)
           VALUES (?, ?, ?, ?, 'active', ?, ?)""",
        (item["id"], user["id"], price_cents, description.strip()[:1000], t, t),
    )
    listing_id = cur.lastrowid
    item_event(conn, item["id"], user["id"], f"Te koop gezet voor {money(price_cents)}")
    card = conn.execute("SELECT name FROM cat.cards WHERE id = ?", (item["card_id"],)).fetchone()
    for row in conn.execute(
        """SELECT user_id FROM wishlist WHERE card_id = ? AND user_id != ?
           AND (max_cents IS NULL OR max_cents >= ?)""", (item["card_id"], user["id"], price_cents)):
        notify(conn, row["user_id"], f"Van je verlanglijst: {card['name'] if card else 'een kaart'} staat te koop "
               f"voor {money(price_cents)}.", f"/advertentie/{listing_id}")
    return listing_id


def withdraw(conn, user, listing) -> None:
    if listing["status"] != "active":
        raise MarketError("Deze advertentie kan niet (meer) worden ingetrokken.")
    if listing["seller_id"] != user["id"] and user["role"] != "admin":
        raise MarketError("Dit is niet jouw advertentie.")
    conn.execute("UPDATE listings SET status = 'withdrawn', updated_at = ? WHERE id = ?", (now(), listing["id"]))
    conn.execute("DELETE FROM cart WHERE listing_id = ?", (listing["id"],))
    item_event(conn, listing["item_id"], user["id"], "Advertentie ingetrokken")


def release_expired(conn) -> None:
    t = now()
    conn.execute(
        """UPDATE listings SET status = 'active', reserved_until = NULL, order_id = NULL, updated_at = ?
           WHERE status = 'reserved' AND reserved_until < ?""", (t, t))


# ---------------------------------------------------------------- winkelwagen

CART_SQL = """
    SELECT l.*, i.card_id, i.variant, i.condition, i.language, i.level, i.grade_company, i.grade, i.photo_media_id,
           c.name AS card_name, c.image, c.local_id, c.price_eur, s.name AS set_name, u.username AS seller_name
    FROM cart ca
    JOIN listings l ON l.id = ca.listing_id
    JOIN items i ON i.id = l.item_id
    JOIN cat.cards c ON c.id = i.card_id
    JOIN cat.sets s ON s.id = c.set_id
    JOIN users u ON u.id = l.seller_id
    WHERE ca.user_id = ?
    ORDER BY u.username, ca.added_at
"""


def cart_lines(conn, user_id: int) -> list[dict]:
    lines = []
    for row in conn.execute(CART_SQL, (user_id,)):
        line = dict(row)
        line["available"] = row["status"] == "active" and row["seller_id"] != user_id
        line["hub_required"] = hub_required(row["price_cents"], row["level"])
        line["hub_optional"] = not line["hub_required"] and hub_optional(row["price_cents"])
        lines.append(line)
    return lines


def quote(lines: list[dict], hub_choice: set[int]) -> dict:
    groups: dict[int, dict] = {}
    for line in lines:
        if not line["available"]:
            continue
        line["hub_chosen"] = line["hub_required"] or (line["hub_optional"] and line["id"] in hub_choice)
        g = groups.setdefault(line["seller_id"], {"seller_id": line["seller_id"], "seller_name": line["seller_name"],
                                                   "lines": []})
        g["lines"].append(line)
    for g in groups.values():
        g["via_hub"] = any(line["hub_chosen"] for line in g["lines"])
        g["subtotal"] = sum(line["price_cents"] for line in g["lines"])
        insured = g["via_hub"] or g["subtotal"] >= config.SHIPPING_INSURED_FROM_CENTS
        g["shipping"] = config.SHIPPING_INSURED_CENTS if insured else config.SHIPPING_STANDARD_CENTS
        g["shipping_label"] = "Verzekerd pakket" if insured else "Brievenbuspakje met track & trace"
        g["hub"] = config.HUB_FEE_CENTS if g["via_hub"] else 0
        g["commission"] = round(g["subtotal"] * config.COMMISSION_PCT / 100)
        g["payout"] = g["subtotal"] + g["shipping"] - g["commission"]
    result = {"groups": list(groups.values()), "unavailable": [ln for ln in lines if not ln["available"]]}
    for key in ("subtotal", "shipping", "hub"):
        result[key] = sum(g[key] for g in result["groups"])
    result["total"] = result["subtotal"] + result["shipping"] + result["hub"]
    return result


ADDRESS_FIELDS = {"name": "naam", "street": "straat en huisnummer", "postal_code": "postcode", "city": "plaats",
                  "country": "land"}


def clean_address(raw) -> dict:
    import re

    address = {}
    for key, label in ADDRESS_FIELDS.items():
        value = (raw.get(key) or "").strip()
        if not value:
            raise MarketError(f"Vul je {label} in.")
        if len(value) > 120:
            raise MarketError(f"Je {label} is te lang.")
        address[key] = value
    if address["country"] not in config.SHIP_COUNTRIES:
        raise MarketError("We verzenden alleen naar Nederland en België.")
    pc = address["postal_code"].replace(" ", "").upper()
    if address["country"] == "NL":
        if not re.fullmatch(r"\d{4}[A-Z]{2}", pc):
            raise MarketError("Vul een geldige postcode in (bijv. 1234 AB).")
        address["postal_code"] = f"{pc[:4]} {pc[4:]}"
    elif not re.fullmatch(r"\d{4}", pc):
        raise MarketError("Vul een geldige Belgische postcode in (4 cijfers).")
    if raw.get("terms") not in ("on", True, "true", "1"):
        raise MarketError("Ga akkoord met de voorwaarden en de kopersbescherming om te bestellen.")
    return address


# ---------------------------------------------------------------- afrekenen

def new_order_number() -> str:
    return f"KK-{time.strftime('%y%m%d')}-" + "".join(secrets.choice(ALPHABET) for _ in range(4))


def checkout(conn, user, address: dict, hub_choice: set[int]) -> tuple[str, str]:
    release_expired(conn)
    conn.commit()
    q = quote(cart_lines(conn, user["id"]), hub_choice)
    if q["unavailable"]:
        raise MarketError("Er staan kaarten in je winkelwagen die niet meer te koop zijn. Haal ze eerst weg.")
    if not q["groups"]:
        raise MarketError("Je winkelwagen is leeg.")
    order_id, number, t = secrets.token_urlsafe(18), new_order_number(), now()
    until = t + config.RESERVATION_MINUTES * 60
    conn.execute("BEGIN IMMEDIATE")
    try:
        for g in q["groups"]:
            for line in g["lines"]:
                cur = conn.execute(
                    """UPDATE listings SET status = 'reserved', reserved_until = ?, order_id = ?, updated_at = ?
                       WHERE id = ? AND status = 'active'""", (until, order_id, t, line["id"]))
                if cur.rowcount != 1:
                    raise MarketError(f"Iemand was je net voor: {line['card_name']} is niet meer beschikbaar.")
        conn.execute(
            """INSERT INTO orders (id, number, buyer_id, created_at, status, address, subtotal_cents, shipping_cents,
                                   hub_cents, total_cents, provider) VALUES (?, ?, ?, ?, 'created', ?, ?, ?, ?, ?, ?)""",
            (order_id, number, user["id"], t, json.dumps(address, ensure_ascii=False), q["subtotal"], q["shipping"],
             q["hub"], q["total"], config.PAYMENT_PROVIDER),
        )
        for g in q["groups"]:
            cur = conn.execute(
                """INSERT INTO shipments (order_id, seller_id, status, via_hub, subtotal_cents, shipping_cents,
                                          hub_cents, commission_cents, payout_cents)
                   VALUES (?, ?, 'awaiting_payment', ?, ?, ?, ?, ?, ?)""",
                (order_id, g["seller_id"], int(g["via_hub"]), g["subtotal"], g["shipping"], g["hub"],
                 g["commission"], g["payout"]),
            )
            for line in g["lines"]:
                title = (f"{line['card_name']} · {line['set_name']} {line['local_id']} · "
                         f"{config.VARIANTS.get(line['variant'], line['variant'])} · {line['condition']}")
                conn.execute(
                    """INSERT INTO order_lines (order_id, shipment_id, listing_id, item_id, card_id, title, price_cents)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (order_id, cur.lastrowid, line["id"], line["item_id"], line["card_id"], title, line["price_cents"]),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    order = {"id": order_id, "number": number, "total_cents": q["total"]}
    try:
        payment = payments.create(order)
    except payments.PaymentError as err:
        conn.execute("UPDATE listings SET status = 'active', reserved_until = NULL, order_id = NULL "
                     "WHERE order_id = ? AND status = 'reserved'", (order_id,))
        conn.execute("UPDATE orders SET status = 'error' WHERE id = ?", (order_id,))
        conn.execute("UPDATE shipments SET status = 'canceled' WHERE order_id = ?", (order_id,))
        conn.commit()
        raise MarketError("Betalen lukt nu niet. Probeer het over een paar minuten opnieuw.") from err
    conn.execute("UPDATE orders SET payment_id = ?, status = ? WHERE id = ?",
                 (payment["payment_id"], payment["status"], order_id))
    ids = [line["id"] for g in q["groups"] for line in g["lines"]]
    conn.execute(f"DELETE FROM cart WHERE user_id = ? AND listing_id IN ({','.join('?' * len(ids))})",
                 (user["id"], *ids))
    conn.commit()
    return order_id, payment["checkout_url"]


def get_order(conn, order_id: str):
    return conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()


def sync_order(conn, order) -> str:
    if order["status"] in FINAL_ORDER:
        return order["status"]
    try:
        status = payments.fetch_status(order)
    except payments.PaymentError:
        return order["status"]
    apply_status(conn, order, status)
    conn.commit()
    return status


def apply_status(conn, order, status: str) -> None:
    if status == order["status"] or order["status"] in FINAL_ORDER:
        return
    t = now()
    oid = order["id"]
    conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, oid))
    if status == "paid":
        conn.execute("UPDATE orders SET paid_at = ? WHERE id = ?", (t, oid))
        lines = conn.execute("SELECT * FROM order_lines WHERE order_id = ?", (oid,)).fetchall()
        ok = True
        for line in lines:
            cur = conn.execute(
                """UPDATE listings SET status = 'sold', order_id = ?, reserved_until = NULL, updated_at = ?
                   WHERE id = ? AND ((status = 'reserved' AND order_id = ?) OR status = 'active')""",
                (oid, t, line["listing_id"], oid))
            ok = ok and cur.rowcount == 1
        if not ok:
            # Betaald nadat de reservering verliep en iemand anders de kaart kocht: terugbetalen.
            conn.execute("UPDATE orders SET conflict = 1 WHERE id = ?", (oid,))
            conn.execute("UPDATE shipments SET status = 'on_hold' WHERE order_id = ?", (oid,))
            notify(conn, order["buyer_id"], f"Bestelling {order['number']}: een kaart was helaas niet meer beschikbaar. "
                   "We betalen je terug.", f"/bestelling/{oid}")
            notify_staff(conn, f"Bestelling {order['number']} is betaald maar heeft een conflict. Terugbetalen.",
                         "/beheer/bestellingen")
            return
        conn.execute("UPDATE shipments SET status = 'to_ship' WHERE order_id = ?", (oid,))
        buyer = conn.execute("SELECT username FROM users WHERE id = ?", (order["buyer_id"],)).fetchone()
        for s in conn.execute("SELECT * FROM shipments WHERE order_id = ?", (oid,)).fetchall():
            where = "naar het KaartKluis-controlecentrum" if s["via_hub"] else "naar de koper"
            notify(conn, s["seller_id"], f"Verkocht! Bestelling {order['number']}: verstuur binnen 3 werkdagen {where}.",
                   "/verkopen")
        for line in lines:
            item_event(conn, line["item_id"], order["buyer_id"],
                       f"Verkocht aan @{buyer['username']} (bestelling {order['number']})")
            conn.execute("DELETE FROM cart WHERE listing_id = ?", (line["listing_id"],))
        notify(conn, order["buyer_id"], f"Betaling ontvangen voor bestelling {order['number']}. De verkoper krijgt bericht.",
               "/aankopen")
    elif status in ("canceled", "expired", "failed"):
        conn.execute("UPDATE listings SET status = 'active', reserved_until = NULL, order_id = NULL "
                     "WHERE order_id = ? AND status = 'reserved'", (oid,))
        conn.execute("UPDATE shipments SET status = 'canceled' WHERE order_id = ?", (oid,))


# ---------------------------------------------------------------- zendingen

def get_shipment(conn, shipment_id: int):
    return conn.execute(
        """SELECT s.*, o.number, o.buyer_id, o.address, o.provider, o.payment_id, o.status AS order_status
           FROM shipments s JOIN orders o ON o.id = s.order_id WHERE s.id = ?""", (shipment_id,)).fetchone()


def shipment_lines(conn, shipment_id: int):
    return conn.execute(
        """SELECT ol.*, c.image, c.name AS card_name, i.level FROM order_lines ol
           JOIN cat.cards c ON c.id = ol.card_id JOIN items i ON i.id = ol.item_id
           WHERE ol.shipment_id = ?""", (shipment_id,)).fetchall()


def ship(conn, shipment, user, carrier: str, tracking: str) -> None:
    if shipment["seller_id"] != user["id"]:
        raise MarketError("Dit is niet jouw verkoop.")
    if shipment["status"] != "to_ship":
        raise MarketError("Deze zending is al verstuurd of geannuleerd.")
    carrier, tracking = carrier.strip()[:40], tracking.strip()[:60]
    if not carrier or len(tracking) < 6:
        raise MarketError("Vul de vervoerder en een geldige track & trace-code in.")
    status = "shipped_to_hub" if shipment["via_hub"] else "shipped"
    conn.execute("UPDATE shipments SET status = ?, carrier = ?, tracking = ?, shipped_at = ? WHERE id = ?",
                 (status, carrier, tracking, now(), shipment["id"]))
    for line in shipment_lines(conn, shipment["id"]):
        item_event(conn, line["item_id"], user["id"],
                   "Verzonden naar het controlecentrum" if shipment["via_hub"] else "Verzonden naar de koper",
                   f"{carrier} {tracking}")
    notify(conn, shipment["buyer_id"], f"Bestelling {shipment['number']} is verzonden ({carrier} {tracking}).", "/aankopen")


def hub_receive(conn, shipment, admin) -> None:
    if shipment["status"] != "shipped_to_hub":
        raise MarketError("Deze zending is niet onderweg naar het controlecentrum.")
    conn.execute("UPDATE shipments SET status = 'at_hub', hub_received_at = ? WHERE id = ?", (now(), shipment["id"]))
    notify(conn, shipment["buyer_id"], f"Bestelling {shipment['number']} is binnen bij ons controlecentrum.", "/aankopen")
    notify(conn, shipment["seller_id"], f"Je zending voor {shipment['number']} is ontvangen door het controlecentrum.",
           "/verkopen")
    audit(conn, admin["id"], "hub.ontvangen", f"zending:{shipment['id']}")


def refund_shipment(conn, shipment, actor_id, reason: str) -> int:
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (shipment["order_id"],)).fetchone()
    amount = shipment["subtotal_cents"] + shipment["shipping_cents"] + shipment["hub_cents"]
    try:
        refund_id = payments.refund(order, amount, f"KaartKluis {order['number']}: {reason}")
    except payments.PaymentError as err:
        raise MarketError(f"Terugbetalen via de betaalprovider mislukte: {err}") from err
    conn.execute("UPDATE shipments SET refund_id = ?, payout_status = 'withheld' WHERE id = ?", (refund_id, shipment["id"]))
    audit(conn, actor_id, "terugbetaling", f"zending:{shipment['id']}", {"bedrag": amount, "reden": reason})
    notify(conn, order["buyer_id"], f"We hebben {money(amount)} terugbetaald voor bestelling {order['number']}.",
           "/aankopen")
    return amount


def hub_decide(conn, shipment, admin, genuine: bool, note: str, tracking: str = "") -> None:
    if shipment["status"] != "at_hub":
        raise MarketError("Deze zending ligt niet in het controlecentrum.")
    t = now()
    lines = shipment_lines(conn, shipment["id"])
    if genuine:
        if len(tracking.strip()) < 6:
            raise MarketError("Vul de track & trace-code van de doorzending naar de koper in.")
        conn.execute(
            """UPDATE shipments SET status = 'shipped', hub_result = 'authenticated', hub_note = ?, hub_tracking = ?,
                   shipped_at = ? WHERE id = ?""", (note, tracking.strip(), t, shipment["id"]))
        for line in lines:
            conn.execute("UPDATE items SET level = MAX(level, 4), updated_at = ? WHERE id = ?", (t, line["item_id"]))
            item_event(conn, line["item_id"], admin["id"], "Fysiek gecontroleerd door het KaartKluis-controlecentrum", note)
        notify(conn, shipment["buyer_id"], f"Goedgekeurd! Bestelling {shipment['number']} is gecontroleerd en onderweg "
               f"naar jou ({tracking.strip()}).", "/aankopen")
        notify(conn, shipment["seller_id"], f"Je kaart(en) voor {shipment['number']} zijn goedgekeurd en doorgestuurd.",
               "/verkopen")
        audit(conn, admin["id"], "hub.goedgekeurd", f"zending:{shipment['id']}", note)
    else:
        if not note.strip():
            raise MarketError("Beschrijf waarom de kaart is afgekeurd.")
        refund_shipment(conn, shipment, admin["id"], "afgekeurd bij echtheidscontrole")
        conn.execute("UPDATE shipments SET status = 'rejected_fake', hub_result = 'failed', hub_note = ? WHERE id = ?",
                     (note, shipment["id"]))
        for line in lines:
            conn.execute("UPDATE items SET level = 0, updated_at = ? WHERE id = ?", (t, line["item_id"]))
            conn.execute("UPDATE listings SET status = 'withdrawn' WHERE id = ?", (line["listing_id"],))
            item_event(conn, line["item_id"], admin["id"], "Afgekeurd bij fysieke controle", note)
        notify(conn, shipment["seller_id"], f"Je zending voor {shipment['number']} is afgekeurd bij de echtheidscontrole: "
               f"{note}. De koper is terugbetaald.", "/verkopen")
        audit(conn, admin["id"], "hub.afgekeurd", f"zending:{shipment['id']}", note)


def complete(conn, shipment, actor_id, how: str) -> None:
    """Afronden: eigendom gaat naar de koper (met de hele verificatiegeschiedenis) en de uitbetaling staat klaar."""
    t = now()
    conn.execute(
        """UPDATE shipments SET status = 'completed', completed_at = ?, delivered_at = COALESCE(delivered_at, ?),
               payout_status = 'pending' WHERE id = ?""", (t, t, shipment["id"]))
    buyer = conn.execute("SELECT id, username FROM users WHERE id = ?", (shipment["buyer_id"],)).fetchone()
    for line in shipment_lines(conn, shipment["id"]):
        conn.execute("UPDATE items SET user_id = ?, purchase_cents = ?, notes = '', updated_at = ? WHERE id = ?",
                     (buyer["id"], line["price_cents"], t, line["item_id"]))
        conn.execute("UPDATE cert_registry SET user_id = ? WHERE item_id = ?", (buyer["id"], line["item_id"]))
        item_event(conn, line["item_id"], actor_id, f"Eigendom overgedragen aan @{buyer['username']}", how)
    notify(conn, shipment["seller_id"], f"Bestelling {shipment['number']} is afgerond. Uitbetaling van "
           f"{money(shipment['payout_cents'])} staat klaar.", "/verkopen")
    notify(conn, buyer["id"], f"De kaart(en) uit {shipment['number']} staan nu in je verzameling. Laat je een beoordeling achter?",
           "/aankopen")


def confirm_received(conn, shipment, user) -> None:
    if shipment["buyer_id"] != user["id"]:
        raise MarketError("Dit is niet jouw aankoop.")
    if shipment["status"] != "shipped":
        raise MarketError("Deze zending is nog niet onderweg naar jou.")
    complete(conn, shipment, user["id"], "bevestigd door de koper")


def auto_complete(conn) -> int:
    cutoff = now() - config.AUTO_COMPLETE_DAYS * 86400
    rows = conn.execute("SELECT id FROM shipments WHERE status = 'shipped' AND shipped_at < ?", (cutoff,)).fetchall()
    for row in rows:
        complete(conn, get_shipment(conn, row["id"]), None, f"automatisch na {config.AUTO_COMPLETE_DAYS} dagen")
    return len(rows)


def open_dispute(conn, shipment, user, reason: str, message: str) -> None:
    if shipment["buyer_id"] != user["id"]:
        raise MarketError("Dit is niet jouw aankoop.")
    if shipment["status"] not in ("to_ship", "shipped"):
        raise MarketError("Voor deze zending kun je (nu) geen geschil openen.")
    if reason not in DISPUTE_REASONS:
        raise MarketError("Kies een reden.")
    if len(message.strip()) < 10:
        raise MarketError("Beschrijf kort wat er aan de hand is.")
    conn.execute(
        """INSERT INTO disputes (shipment_id, opened_by, reason, message, prev_status, created_at)
           VALUES (?, ?, ?, ?, ?, ?)""", (shipment["id"], user["id"], reason, message.strip()[:2000], shipment["status"], now()))
    conn.execute("UPDATE shipments SET status = 'disputed' WHERE id = ?", (shipment["id"],))
    notify(conn, shipment["seller_id"], f"De koper heeft een geschil geopend voor {shipment['number']}: "
           f"{DISPUTE_REASONS[reason]}. KaartKluis bemiddelt.", "/verkopen")
    notify_staff(conn, f"Nieuw geschil voor {shipment['number']}.", "/beheer/geschillen")


def resolve_dispute(conn, dispute, admin, decision: str, note: str) -> None:
    if dispute["status"] != "open":
        raise MarketError("Dit geschil is al afgehandeld.")
    if not note.strip():
        raise MarketError("Leg je besluit kort uit; koper en verkoper zien deze tekst.")
    shipment = get_shipment(conn, dispute["shipment_id"])
    if decision == "refund":
        refund_shipment(conn, shipment, admin["id"], "geschil")
        conn.execute("UPDATE shipments SET status = 'refunded' WHERE id = ?", (shipment["id"],))
        for line in shipment_lines(conn, shipment["id"]):
            conn.execute("UPDATE listings SET status = 'withdrawn' WHERE id = ?", (line["listing_id"],))
            item_event(conn, line["item_id"], admin["id"], "Verkoop teruggedraaid na geschil", note)
        status = "refunded"
    elif decision == "reject":
        if dispute["prev_status"] == "shipped":
            conn.execute("UPDATE shipments SET status = 'shipped' WHERE id = ?", (shipment["id"],))
            complete(conn, get_shipment(conn, shipment["id"]), admin["id"], "afgerond na geschil")
        else:
            conn.execute("UPDATE shipments SET status = ? WHERE id = ?", (dispute["prev_status"], shipment["id"]))
        status = "rejected"
    else:
        raise MarketError("Onbekend besluit.")
    conn.execute("UPDATE disputes SET status = ?, resolution = ?, resolved_at = ?, resolved_by = ? WHERE id = ?",
                 (status, note.strip(), now(), admin["id"], dispute["id"]))
    for uid in (shipment["buyer_id"], shipment["seller_id"]):
        notify(conn, uid, f"Geschil over {shipment['number']} afgehandeld: {note.strip()}",
               "/aankopen" if uid == shipment["buyer_id"] else "/verkopen")
    audit(conn, admin["id"], f"geschil.{status}", f"geschil:{dispute['id']}", note)


def refund_order(conn, order, admin, note: str) -> None:
    """Voor bestellingen met een conflict: alles terugbetalen en verkochte kaarten weer vrijgeven."""
    if order["status"] != "paid" or not order["conflict"]:
        raise MarketError("Alleen betaalde bestellingen met een conflict kun je hier volledig terugbetalen.")
    for s in conn.execute("SELECT id FROM shipments WHERE order_id = ? AND status = 'on_hold'", (order["id"],)).fetchall():
        shipment = get_shipment(conn, s["id"])
        refund_shipment(conn, shipment, admin["id"], note or "conflict")
        conn.execute("UPDATE shipments SET status = 'refunded' WHERE id = ?", (shipment["id"],))
    conn.execute("UPDATE listings SET status = 'active', order_id = NULL WHERE order_id = ? AND status = 'sold'",
                 (order["id"],))
    conn.execute("UPDATE orders SET conflict = 2 WHERE id = ?", (order["id"],))


def mark_paid_out(conn, shipment, admin) -> None:
    if shipment["payout_status"] != "pending":
        raise MarketError("Deze uitbetaling staat niet klaar.")
    conn.execute("UPDATE shipments SET payout_status = 'paid', paid_out_at = ? WHERE id = ?", (now(), shipment["id"]))
    notify(conn, shipment["seller_id"], f"{money(shipment['payout_cents'])} uitbetaald voor bestelling {shipment['number']}.",
           "/verkopen")
    audit(conn, admin["id"], "uitbetaald", f"zending:{shipment['id']}", {"bedrag": shipment["payout_cents"]})


def rate(conn, shipment, user, stars: int, comment: str) -> None:
    if shipment["buyer_id"] != user["id"]:
        raise MarketError("Dit is niet jouw aankoop.")
    if shipment["status"] != "completed":
        raise MarketError("Beoordelen kan na afronding.")
    if not 1 <= stars <= 5:
        raise MarketError("Kies 1 tot 5 sterren.")
    if conn.execute("SELECT 1 FROM ratings WHERE shipment_id = ?", (shipment["id"],)).fetchone():
        raise MarketError("Je hebt deze verkoop al beoordeeld.")
    conn.execute("INSERT INTO ratings (shipment_id, rater_id, seller_id, stars, comment, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                 (shipment["id"], user["id"], shipment["seller_id"], stars, comment.strip()[:500], now()))


def seller_stats(conn, user_id: int) -> dict:
    row = conn.execute(
        """SELECT (SELECT AVG(stars) FROM ratings WHERE seller_id = ?) AS stars,
                  (SELECT COUNT(*) FROM ratings WHERE seller_id = ?) AS n_ratings,
                  (SELECT COUNT(*) FROM shipments WHERE seller_id = ? AND status = 'completed') AS sales,
                  (SELECT COUNT(*) FROM shipments WHERE seller_id = ? AND status IN ('refunded', 'rejected_fake')) AS problems""",
        (user_id, user_id, user_id, user_id)).fetchone()
    return dict(row)
