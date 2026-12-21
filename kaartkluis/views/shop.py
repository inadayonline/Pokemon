"""Kopen en verkopen: advertenties, winkelwagen, afrekenen, bestellingen, zendingen en de Mollie-webhook."""

from __future__ import annotations

import json
import re

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import catalog, config, market, payments
from ..security import login_required, safe_next, throttle
from ..util import get_db, notify_staff, now, to_cents

bp = Blueprint("market", __name__)


def flash_back(message: str, category: str, endpoint: str, **kw):
    flash(message, category)
    return redirect(url_for(endpoint, **kw))


# ---------------------------------------------------------------- advertenties

@bp.route("/markt/verkoop/<int:item_id>", methods=["GET", "POST"])
@login_required
def sell(item_id):
    conn = get_db()
    item = conn.execute(
        """SELECT i.*, c.name AS card_name, c.image, c.prices, c.price_eur, c.local_id, s.name AS set_name
           FROM items i JOIN cat.cards c ON c.id = i.card_id JOIN cat.sets s ON s.id = c.set_id
           WHERE i.id = ? AND i.user_id = ? AND i.quantity > 0""", (item_id, g.user["id"])).fetchone()
    if not item:
        abort(404)
    market_value = catalog.variant_price(item, item["variant"])
    if request.method == "POST":
        price = to_cents(request.form.get("price"))
        try:
            listing_id = market.create_listing(conn, g.user, item, price or 0, request.form.get("description", ""))
        except market.MarketError as err:
            flash(str(err), "error")
            return render_template("market/sell.html", item=item, market_value=market_value, form=request.form), 400
        conn.commit()
        flash("Je kaart staat te koop!", "success")
        return redirect(url_for("public.listing", listing_id=listing_id))
    suggested = f"{market_value:.2f}".replace(".", ",") if market_value else ""
    return render_template("market/sell.html", item=item, market_value=market_value, form={"price": suggested},
                           rules=config.LISTING_RULES)


@bp.post("/advertentie/<int:listing_id>/intrekken")
@login_required
def withdraw(listing_id):
    conn = get_db()
    listing = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if not listing:
        abort(404)
    try:
        market.withdraw(conn, g.user, listing)
    except market.MarketError as err:
        return flash_back(str(err), "error", "public.listing", listing_id=listing_id)
    conn.commit()
    return flash_back("Advertentie ingetrokken.", "info", "collection.item", item_id=listing["item_id"])


# ---------------------------------------------------------------- winkelwagen

@bp.get("/winkelwagen")
@login_required
def cart():
    conn = get_db()
    market.release_expired(conn)
    conn.commit()
    lines = market.cart_lines(conn, g.user["id"])
    return render_template("market/cart.html", q=market.quote(lines, set()))


@bp.post("/winkelwagen/<int:listing_id>")
@login_required
def cart_add(listing_id):
    conn = get_db()
    listing = conn.execute("SELECT * FROM listings WHERE id = ?", (listing_id,)).fetchone()
    if not listing or listing["status"] != "active":
        return flash_back("Deze kaart is niet meer te koop.", "error", "public.marketplace")
    if listing["seller_id"] == g.user["id"]:
        return flash_back("Je kunt je eigen kaart niet kopen.", "error", "public.listing", listing_id=listing_id)
    conn.execute("INSERT OR IGNORE INTO cart (user_id, listing_id, added_at) VALUES (?, ?, ?)",
                 (g.user["id"], listing_id, now()))
    conn.commit()
    return flash_back("In je winkelwagen gezet.", "success", "market.cart")


@bp.post("/winkelwagen/<int:listing_id>/weg")
@login_required
def cart_remove(listing_id):
    conn = get_db()
    conn.execute("DELETE FROM cart WHERE user_id = ? AND listing_id = ?", (g.user["id"], listing_id))
    conn.commit()
    return redirect(url_for("market.cart"))


def hub_choice() -> set[int]:
    return {int(x) for x in request.form.getlist("hub") if x.isdigit()}


@bp.route("/afrekenen", methods=["GET", "POST"])
@login_required
def checkout():
    conn = get_db()
    lines = market.cart_lines(conn, g.user["id"])
    if request.method == "POST":
        throttle(f"checkout:{g.user['id']}", 10, 600)
        if request.form.get("step") == "recalc":
            return render_template("market/checkout.html", q=market.quote(lines, hub_choice()), form=request.form)
        if config.PAYMENT_PROVIDER == "none":
            flash("Betalen is nog niet ingesteld (zie .env.example).", "error")
            return render_template("market/checkout.html", q=market.quote(lines, hub_choice()), form=request.form), 503
        try:
            address = market.clean_address(request.form)
            order_id, checkout_url = market.checkout(conn, g.user, address, hub_choice())
        except market.MarketError as err:
            flash(str(err), "error")
            lines = market.cart_lines(conn, g.user["id"])
            return render_template("market/checkout.html", q=market.quote(lines, hub_choice()), form=request.form), 400
        return redirect(checkout_url)
    q = market.quote(lines, set())
    if not q["groups"]:
        return flash_back("Je winkelwagen is leeg.", "info", "market.cart")
    last = conn.execute("SELECT address FROM orders WHERE buyer_id = ? ORDER BY created_at DESC LIMIT 1",
                        (g.user["id"],)).fetchone()
    form = json.loads(last["address"]) if last else {"country": "NL"}
    return render_template("market/checkout.html", q=q, form=form)


# ---------------------------------------------------------------- bestellingen

def buyer_order(order_id: str):
    order = market.get_order(get_db(), order_id)
    if not order or order["buyer_id"] != g.user["id"]:
        abort(404)
    return order


@bp.get("/bestelling/<order_id>")
@login_required
def order(order_id):
    conn = get_db()
    order = buyer_order(order_id)
    status = market.sync_order(conn, order)
    order = market.get_order(conn, order_id)
    lines = conn.execute(
        """SELECT ol.*, c.image FROM order_lines ol JOIN cat.cards c ON c.id = ol.card_id WHERE ol.order_id = ?""",
        (order_id,)).fetchall()
    return render_template("market/order.html", order=order, status=status, lines=lines,
                           address=json.loads(order["address"]))


@bp.get("/api/bestelling/<order_id>")
@login_required
def order_status(order_id):
    conn = get_db()
    order = buyer_order(order_id)
    return jsonify(status=market.sync_order(conn, order), number=order["number"])


@bp.route("/dev/betalen/<order_id>", methods=["GET", "POST"])
@login_required
def fake_payment(order_id):
    """Nagebootste betaalpagina; bestaat alleen lokaal en zonder Mollie-sleutel."""
    if not config.FAKE_PAYMENTS:
        abort(404)
    conn = get_db()
    order = buyer_order(order_id)
    if order["provider"] != "fake":
        abort(404)
    if request.method == "POST":
        status = request.form.get("status")
        if status in ("paid", "failed", "canceled", "expired"):
            market.apply_status(conn, order, status)
            conn.commit()
        return redirect(url_for("market.order", order_id=order_id))
    return render_template("market/fake_pay.html", order=order)


@bp.post("/api/mollie/webhook")
def mollie_webhook():
    payment_id = request.form.get("id", "")
    if not re.fullmatch(r"tr_[A-Za-z0-9]+", payment_id):
        return "", 200
    conn = get_db()
    order = conn.execute("SELECT * FROM orders WHERE payment_id = ?", (payment_id,)).fetchone()
    if not order:
        return "", 200
    try:
        status = payments.fetch_status(order)
    except payments.PaymentError:
        return "", 503  # Mollie probeert het later opnieuw
    market.apply_status(conn, order, status)
    conn.commit()
    return "", 200


# ---------------------------------------------------------------- aankopen en verkopen

SHIPMENT_SQL = """
    SELECT s.*, o.number, o.buyer_id, o.address, o.created_at AS ordered_at, o.status AS order_status,
           ub.username AS buyer_name, us.username AS seller_name,
           (SELECT stars FROM ratings r WHERE r.shipment_id = s.id) AS rated,
           (SELECT id FROM disputes d WHERE d.shipment_id = s.id AND d.status = 'open') AS open_dispute
    FROM shipments s JOIN orders o ON o.id = s.order_id
    JOIN users ub ON ub.id = o.buyer_id JOIN users us ON us.id = s.seller_id
"""


def with_lines(conn, shipments):
    return [{**dict(s), "lines": market.shipment_lines(conn, s["id"]),
             "address_data": json.loads(s["address"])} for s in shipments]


@bp.get("/aankopen")
@login_required
def purchases():
    conn = get_db()
    rows = conn.execute(SHIPMENT_SQL + " WHERE o.buyer_id = ? AND o.status = 'paid' ORDER BY o.created_at DESC",
                        (g.user["id"],)).fetchall()
    pending = conn.execute(
        "SELECT * FROM orders WHERE buyer_id = ? AND status IN ('created', 'open', 'pending') ORDER BY created_at DESC",
        (g.user["id"],)).fetchall()
    return render_template("market/purchases.html", shipments=with_lines(conn, rows), pending=pending,
                           reasons=market.DISPUTE_REASONS)


@bp.get("/verkopen")
@login_required
def sales():
    conn = get_db()
    rows = conn.execute(SHIPMENT_SQL + " WHERE s.seller_id = ? AND o.status = 'paid' ORDER BY o.created_at DESC",
                        (g.user["id"],)).fetchall()
    listings = conn.execute(
        """SELECT l.*, c.name AS card_name, c.image, s.name AS set_name, i.level FROM listings l
           JOIN items i ON i.id = l.item_id JOIN cat.cards c ON c.id = i.card_id JOIN cat.sets s ON s.id = c.set_id
           WHERE l.seller_id = ? AND l.status IN ('active', 'reserved') ORDER BY l.created_at DESC""",
        (g.user["id"],)).fetchall()
    totals = conn.execute(
        """SELECT COALESCE(SUM(CASE WHEN payout_status = 'pending' THEN payout_cents END), 0) AS pending,
                  COALESCE(SUM(CASE WHEN payout_status = 'paid' THEN payout_cents END), 0) AS paid
           FROM shipments WHERE seller_id = ?""", (g.user["id"],)).fetchone()
    return render_template("market/sales.html", shipments=with_lines(conn, rows), listings=listings, totals=totals)


def shipment_action(shipment_id: int, action, ok_message: str, back: str):
    conn = get_db()
    shipment = market.get_shipment(conn, shipment_id)
    if not shipment:
        abort(404)
    try:
        action(conn, shipment)
    except market.MarketError as err:
        conn.rollback()
        return flash_back(str(err), "error", back)
    conn.commit()
    return flash_back(ok_message, "success", back)


@bp.post("/zending/<int:shipment_id>/verzonden")
@login_required
def shipped(shipment_id):
    return shipment_action(
        shipment_id, lambda conn, s: market.ship(conn, s, g.user, request.form.get("carrier", ""),
                                                 request.form.get("tracking", "")),
        "Gemarkeerd als verzonden. De koper krijgt bericht.", "market.sales")


@bp.post("/zending/<int:shipment_id>/ontvangen")
@login_required
def received(shipment_id):
    return shipment_action(shipment_id, lambda conn, s: market.confirm_received(conn, s, g.user),
                           "Top! De kaart staat nu in je verzameling, met de hele geschiedenis erbij.", "market.purchases")


@bp.post("/zending/<int:shipment_id>/geschil")
@login_required
def dispute(shipment_id):
    return shipment_action(
        shipment_id, lambda conn, s: market.open_dispute(conn, s, g.user, request.form.get("reason", ""),
                                                         request.form.get("message", "")),
        "Geschil geopend. Het geld blijft vaststaan tot we het hebben uitgezocht.", "market.purchases")


@bp.post("/zending/<int:shipment_id>/beoordeling")
@login_required
def rate(shipment_id):
    stars = request.form.get("stars", "0")
    return shipment_action(
        shipment_id, lambda conn, s: market.rate(conn, s, g.user, int(stars) if stars.isdigit() else 0,
                                                 request.form.get("comment", "")),
        "Bedankt voor je beoordeling!", "market.purchases")


@bp.post("/melden")
@login_required
def report():
    throttle(f"report:{g.user['id']}", 20, 3600)
    target_type = request.form.get("target_type")
    target_id = request.form.get("target_id", "")
    reason = request.form.get("reason", "").strip()[:1000]
    back = safe_next(request.form.get("next"), "/")
    if target_type not in ("listing", "user", "item") or not target_id.isdigit() or len(reason) < 5:
        flash("Geef een korte reden op.", "error")
        return redirect(back)
    conn = get_db()
    conn.execute("INSERT INTO reports (reporter_id, target_type, target_id, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                 (g.user["id"], target_type, int(target_id), reason, now()))
    notify_staff(conn, f"Nieuwe melding over {target_type} #{target_id}.", "/beheer/meldingen", roles=("moderator", "admin"))
    conn.commit()
    flash("Bedankt, we kijken ernaar.", "success")
    return redirect(back)
