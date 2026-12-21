"""Openbare pagina's: home, catalogus, sets, kaarten, markt, profielen, uitleg en foto's."""

from __future__ import annotations

from flask import Blueprint, abort, g, jsonify, render_template, request, send_file

from .. import catalog, config, imaging, market
from ..security import is_staff
from ..util import get_db, loads

bp = Blueprint("public", __name__)

LISTING_SQL = """
    SELECT l.*, i.card_id, i.variant, i.condition, i.language, i.level, i.grade_company, i.grade, i.photo_media_id,
           c.name AS card_name, c.image, c.local_id, c.rarity, c.price_eur, s.id AS set_id, s.name AS set_name,
           s.official AS set_official, u.username AS seller_name, u.city AS seller_city
    FROM listings l
    JOIN items i ON i.id = l.item_id
    JOIN cat.cards c ON c.id = i.card_id
    JOIN cat.sets s ON s.id = c.set_id
    JOIN users u ON u.id = l.seller_id
"""


def owned_counts(conn, card_ids=None) -> dict[str, int]:
    if not g.user:
        return {}
    rows = conn.execute("SELECT card_id, SUM(quantity) AS n FROM items WHERE user_id = ? AND quantity > 0 GROUP BY card_id",
                        (g.user["id"],)).fetchall()
    return {r["card_id"]: r["n"] for r in rows}


def wished(conn) -> set[str]:
    if not g.user:
        return set()
    return {r[0] for r in conn.execute("SELECT card_id FROM wishlist WHERE user_id = ?", (g.user["id"],))}


@bp.get("/")
def home():
    conn = get_db()
    stats = catalog.stats(conn)
    listings = conn.execute(LISTING_SQL + " WHERE l.status = 'active' ORDER BY l.created_at DESC LIMIT 8").fetchall()
    newest_sets = conn.execute("SELECT * FROM cat.sets ORDER BY release_date DESC LIMIT 6").fetchall()
    top = catalog.top_cards(conn, 6)
    verified = conn.execute("SELECT COUNT(*) FROM items WHERE level >= 1").fetchone()[0]
    return render_template("home.html", stats=stats, listings=listings, newest_sets=newest_sets, top=top,
                           verified=verified)


@bp.get("/kaarten")
def cards():
    conn = get_db()
    args = request.args
    page = max(1, args.get("pagina", 1, type=int))
    rows, total = catalog.search(conn, q=args.get("q", ""), set_id=args.get("set", ""), rarity=args.get("zeldzaamheid", ""),
                                 type_=args.get("type", ""), category=args.get("soort", ""),
                                 sort=args.get("sorteer", "relevantie"), page=page)
    sets = conn.execute("SELECT id, name FROM cat.sets ORDER BY release_date DESC").fetchall()
    return render_template("catalog.html", rows=rows, total=total, page=page, pages=max(1, -(-total // 48)),
                           sets=sets, rarities=catalog.rarities(conn), sorts=catalog.SORTS,
                           owned=owned_counts(conn), stats=catalog.stats(conn))


@bp.get("/sets")
def sets():
    conn = get_db()
    progress = {}
    if g.user:
        for r in conn.execute(
            """SELECT c.set_id, COUNT(DISTINCT i.card_id) AS n FROM items i JOIN cat.cards c ON c.id = i.card_id
               WHERE i.user_id = ? AND i.quantity > 0 GROUP BY c.set_id""", (g.user["id"],)):
            progress[r["set_id"]] = r["n"]
    return render_template("sets.html", groups=catalog.sets_grouped(conn), progress=progress)


@bp.get("/sets/<set_id>")
def set_page(set_id):
    conn = get_db()
    s = catalog.get_set(conn, set_id)
    if not s:
        abort(404)
    rows, _ = catalog.search(conn, set_id=set_id, per_page=1000)
    owned = owned_counts(conn)
    have = sum(1 for r in rows if r["id"] in owned)
    return render_template("set.html", s=s, rows=rows, owned=owned, wished=wished(conn), have=have,
                           value=catalog.set_value(conn, set_id))


@bp.get("/kaart/<card_id>")
def card(card_id):
    conn = get_db()
    card = catalog.ensure_fresh(conn, catalog.get_card(conn, card_id))
    if not card:
        abort(404)
    listings = conn.execute(LISTING_SQL + " WHERE i.card_id = ? AND l.status = 'active' ORDER BY l.price_cents",
                            (card_id,)).fetchall()
    sold = conn.execute(
        """SELECT ol.price_cents, s.completed_at, i.variant, i.condition, i.level FROM order_lines ol
           JOIN shipments s ON s.id = ol.shipment_id JOIN items i ON i.id = ol.item_id
           WHERE ol.card_id = ? AND s.status = 'completed' ORDER BY s.completed_at DESC LIMIT 5""", (card_id,)).fetchall()
    mine = []
    in_wishlist = None
    if g.user:
        mine = conn.execute("SELECT * FROM items WHERE user_id = ? AND card_id = ? ORDER BY level DESC",
                            (g.user["id"], card_id)).fetchall()
        in_wishlist = conn.execute("SELECT * FROM wishlist WHERE user_id = ? AND card_id = ?",
                                   (g.user["id"], card_id)).fetchone()
    neighbours = conn.execute("SELECT id, name, local_id FROM cat.cards WHERE set_id = ? ORDER BY sort_num, local_id",
                              (card["set_id"],)).fetchall()
    ids = [n["id"] for n in neighbours]
    pos = ids.index(card_id) if card_id in ids else -1
    prev_card = neighbours[pos - 1] if pos > 0 else None
    next_card = neighbours[pos + 1] if 0 <= pos < len(ids) - 1 else None
    return render_template(
        "card.html", card=card, data=catalog.card_data(card), prices=catalog.card_prices(card),
        history=[{"day": d, "value": v} for d, v in catalog.price_history(conn, card_id)], listings=listings, sold=sold, mine=mine,
        in_wishlist=in_wishlist, prev_card=prev_card, next_card=next_card, variants=available_variants(card),
    )


def available_variants(card) -> list[str]:
    """Varianten die van deze kaart bestaan (volgens TCGdex); onbekend = alles tonen."""
    flags = loads(card["variants"], {}) or {}
    found = [k for k in config.VARIANTS if flags.get(k)]
    return found or list(config.VARIANTS)


@bp.get("/markt")
def marketplace():
    conn = get_db()
    args = request.args
    where, params = ["l.status = 'active'"], []
    q = args.get("q", "").strip()
    if q:
        where.append("(c.name LIKE ? OR s.name LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    min_level = args.get("niveau", 0, type=int)
    if min_level:
        where.append("i.level >= ?")
        params.append(min_level)
    max_price = args.get("max", 0, type=int)
    if max_price:
        where.append("l.price_cents <= ?")
        params.append(max_price * 100)
    order = {"prijs_laag": "l.price_cents ASC", "prijs_hoog": "l.price_cents DESC", "niveau": "i.level DESC, l.price_cents DESC"
             }.get(args.get("sorteer", ""), "l.created_at DESC")
    rows = conn.execute(LISTING_SQL + " WHERE " + " AND ".join(where) + f" ORDER BY {order} LIMIT 120", params).fetchall()
    return render_template("market.html", rows=rows)


def listing_photos(conn, item_id: int):
    return conn.execute(
        """SELECT m.* FROM media m JOIN verifications v ON v.id = m.verification_id
           WHERE v.item_id = ? AND v.status = 'approved' AND m.kind IN ('front', 'back')
           ORDER BY v.id DESC, m.kind DESC LIMIT 2""", (item_id,)).fetchall()


@bp.get("/advertentie/<int:listing_id>")
def listing(listing_id):
    conn = get_db()
    row = conn.execute(LISTING_SQL + " WHERE l.id = ?", (listing_id,)).fetchone()
    if not row or (row["status"] == "withdrawn" and not (g.user and (g.user["id"] == row["seller_id"] or is_staff()))):
        abort(404)
    events = conn.execute("SELECT * FROM item_events WHERE item_id = ? ORDER BY created_at, id", (row["item_id"],)).fetchall()
    ratings = conn.execute(
        """SELECT r.*, u.username FROM ratings r JOIN users u ON u.id = r.rater_id WHERE r.seller_id = ?
           ORDER BY r.created_at DESC LIMIT 5""", (row["seller_id"],)).fetchall()
    in_cart = g.user is not None and conn.execute("SELECT 1 FROM cart WHERE user_id = ? AND listing_id = ?",
                                                  (g.user["id"], listing_id)).fetchone() is not None
    return render_template(
        "listing.html", l=row, photos=listing_photos(conn, row["item_id"]), events=events, ratings=ratings,
        stats=market.seller_stats(conn, row["seller_id"]), in_cart=in_cart,
        hub_required=market.hub_required(row["price_cents"], row["level"]),
        hub_optional=market.hub_optional(row["price_cents"]),
    )


@bp.get("/u/<username>")
def profile(username):
    conn = get_db()
    person = conn.execute("SELECT * FROM users WHERE username = ? AND banned = 0", (username,)).fetchone()
    if not person:
        abort(404)
    own = g.user and g.user["id"] == person["id"]
    if not person["public_profile"] and not own and not is_staff():
        return render_template("profile.html", person=person, hidden=True)
    showcase = conn.execute(
        """SELECT i.*, c.name AS card_name, c.image, c.price_eur, c.prices, s.name AS set_name, c.local_id
           FROM items i JOIN cat.cards c ON c.id = i.card_id JOIN cat.sets s ON s.id = c.set_id
           WHERE i.user_id = ? AND i.quantity > 0 AND i.level >= 1 ORDER BY i.level DESC, c.price_eur DESC LIMIT 48""",
        (person["id"],)).fetchall()
    totals = conn.execute(
        "SELECT COUNT(*) AS items, COALESCE(SUM(quantity), 0) AS cards, COUNT(DISTINCT card_id) AS uniq "
        "FROM items WHERE user_id = ? AND quantity > 0", (person["id"],)).fetchone()
    listings = conn.execute(LISTING_SQL + " WHERE l.seller_id = ? AND l.status = 'active' ORDER BY l.created_at DESC",
                            (person["id"],)).fetchall()
    ratings = conn.execute(
        """SELECT r.*, u.username FROM ratings r JOIN users u ON u.id = r.rater_id WHERE r.seller_id = ?
           ORDER BY r.created_at DESC LIMIT 10""", (person["id"],)).fetchall()
    return render_template("profile.html", person=person, hidden=False, showcase=showcase, totals=totals,
                           listings=listings, ratings=ratings, stats=market.seller_stats(conn, person["id"]))


@bp.get("/hoe-het-werkt")
def how():
    return render_template("pages/how.html")


@bp.get("/voorwaarden")
def terms():
    return render_template("pages/terms.html")


@bp.get("/privacy")
def privacy():
    return render_template("pages/privacy.html")


@bp.get("/api/zoek")
def api_search():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify(results=[])
    return jsonify(results=catalog.suggestions(get_db(), q, limit=8))


def can_view_media(conn, m) -> bool:
    user = g.user
    if user and (user["id"] == m["user_id"] or is_staff(user)):
        return True
    if m["kind"] == "video":
        return False
    v = conn.execute("SELECT * FROM verifications WHERE id = ?", (m["verification_id"],)).fetchone()
    if not v or v["status"] != "approved":
        return False
    item = conn.execute("SELECT i.*, u.public_profile FROM items i JOIN users u ON u.id = i.user_id WHERE i.id = ?",
                        (v["item_id"],)).fetchone()
    if not item:
        return False
    if user and user["id"] == item["user_id"]:
        return True
    if market.open_listing(conn, item["id"]):
        return True
    return bool(item["public_profile"]) and item["level"] >= 1


@bp.get("/media/<int:media_id>")
def media(media_id):
    conn = get_db()
    m = conn.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
    if not m or not can_view_media(conn, m):
        abort(404)
    try:
        path = imaging.absolute(m["path"])
    except imaging.MediaError:
        abort(404)
    if not path.exists():
        abort(404)
    return send_file(path, mimetype=m["mime"], conditional=True, max_age=0)


@bp.get("/gezondheid")
def health():
    stats = catalog.stats(get_db())
    return {"ok": True, "kaarten": stats["cards"], "betalen": config.PAYMENT_PROVIDER}
