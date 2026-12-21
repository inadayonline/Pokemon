"""Verzameling: overzicht, toevoegen, scannen, import/export, verlanglijst en verificatie per exemplaar."""

from __future__ import annotations

import csv
import io
import time

from flask import Blueprint, Response, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import ai, catalog, config, grading, imaging, market, verification
from ..security import is_staff, login_required, safe_next, throttle
from ..util import audit, get_db, item_event, loads, now, to_cents

bp = Blueprint("collection", __name__)

ITEM_SQL = """
    SELECT i.*, c.name AS card_name, c.image, c.local_id, c.rarity, c.prices, c.price_eur, c.set_id,
           s.name AS set_name, s.official AS set_official, s.release_date,
           (SELECT l.id FROM listings l WHERE l.item_id = i.id AND l.status IN ('active', 'reserved')) AS listing_id,
           (SELECT v.status FROM verifications v WHERE v.item_id = i.id AND v.status IN ('analyzing', 'pending')
            ORDER BY v.id DESC LIMIT 1) AS open_verification
    FROM items i JOIN cat.cards c ON c.id = i.card_id JOIN cat.sets s ON s.id = c.set_id
"""


def item_value_cents(row) -> int:
    value = catalog.variant_price(row, row["variant"])
    return int(round((value or 0) * 100)) * row["quantity"]


def own_item(item_id: int, allow_staff: bool = False):
    item = get_db().execute(ITEM_SQL + " WHERE i.id = ?", (item_id,)).fetchone()
    if not item or (item["user_id"] != g.user["id"] and not (allow_staff and is_staff())):
        abort(404)
    return item


# ---------------------------------------------------------------- overzicht

@bp.get("/verzameling")
@login_required
def overview():
    conn = get_db()
    args = request.args
    rows = conn.execute(ITEM_SQL + " WHERE i.user_id = ? AND i.quantity > 0", (g.user["id"],)).fetchall()
    items = []
    total_value = total_cost = 0
    levels = {lvl: 0 for lvl in config.LEVELS}
    for r in rows:
        value = item_value_cents(r)
        total_value += value
        total_cost += (r["purchase_cents"] or 0) * r["quantity"]
        levels[r["level"]] += r["quantity"]
        items.append({**dict(r), "value_cents": value})
    today = time.strftime("%Y-%m-%d")
    conn.execute("INSERT OR REPLACE INTO value_snapshots (user_id, day, value_cents) VALUES (?, ?, ?)",
                 (g.user["id"], today, total_value))
    conn.commit()
    history = conn.execute(
        "SELECT day, value_cents FROM value_snapshots WHERE user_id = ? ORDER BY day DESC LIMIT 180",
        (g.user["id"],)).fetchall()[::-1]

    q = args.get("q", "").strip().lower()
    if q:
        items = [i for i in items if q in i["card_name"].lower() or q in i["set_name"].lower()]
    if args.get("niveau", type=int):
        items = [i for i in items if i["level"] >= args.get("niveau", type=int)]
    sort = args.get("sorteer", "waarde")
    keys = {
        "waarde": lambda i: -i["value_cents"],
        "nieuw": lambda i: -i["created_at"],
        "set": lambda i: (i["release_date"] or "", i["set_name"], i["local_id"]),
        "naam": lambda i: i["card_name"].lower(),
        "niveau": lambda i: (-i["level"], -i["value_cents"]),
    }
    items.sort(key=keys.get(sort, keys["waarde"]))
    return render_template(
        "collection/overview.html", items=items, total_value=total_value, total_cost=total_cost,
        n_cards=sum(r["quantity"] for r in rows), n_unique=len({r["card_id"] for r in rows}), levels=levels,
        history=[{"day": h["day"], "value": h["value_cents"] / 100} for h in history],
    )


@bp.get("/verzameling/sets")
@login_required
def set_progress():
    conn = get_db()
    rows = conn.execute(
        """SELECT s.*, COUNT(DISTINCT i.card_id) AS have,
                  (SELECT COUNT(*) FROM cat.cards c2 WHERE c2.set_id = s.id) AS n_cards
           FROM items i JOIN cat.cards c ON c.id = i.card_id JOIN cat.sets s ON s.id = c.set_id
           WHERE i.user_id = ? AND i.quantity > 0 GROUP BY s.id ORDER BY (1.0 * COUNT(DISTINCT i.card_id) /
               MAX(1, (SELECT COUNT(*) FROM cat.cards c3 WHERE c3.set_id = s.id))) DESC""",
        (g.user["id"],)).fetchall()
    return render_template("collection/sets.html", rows=rows)


# ---------------------------------------------------------------- toevoegen

def clean_item_form(form) -> dict:
    variant = form.get("variant", "normal")
    condition = form.get("condition", "NM")
    language = form.get("language", "EN")
    try:
        quantity = int(form.get("quantity", 1))
    except ValueError:
        quantity = 0
    errors = []
    if variant not in config.VARIANTS:
        errors.append("Kies een geldige variant.")
    if condition not in config.CONDITIONS:
        errors.append("Kies een geldige staat.")
    if language not in config.LANGUAGES:
        errors.append("Kies een geldige taal.")
    if not 1 <= quantity <= 999:
        errors.append("Aantal moet tussen 1 en 999 liggen.")
    purchase = form.get("purchase", "").strip()
    purchase_cents = to_cents(purchase) if purchase else None
    if purchase and purchase_cents is None:
        errors.append("Vul een geldige aankoopprijs in, bijv. 12,50.")
    if errors:
        raise ValueError(" ".join(errors))
    return {"variant": variant, "condition": condition, "language": language, "quantity": quantity,
            "purchase_cents": purchase_cents, "notes": form.get("notes", "").strip()[:500]}


def add_item(conn, user_id: int, card_id: str, data: dict) -> int:
    """Voegt toe; een gelijk, ongeverifieerd en niet te koop gezet exemplaar wordt opgehoogd."""
    same = conn.execute(
        """SELECT i.id FROM items i WHERE i.user_id = ? AND i.card_id = ? AND i.variant = ? AND i.condition = ?
           AND i.language = ? AND i.level = 0 AND i.cert_number IS NULL
           AND NOT EXISTS (SELECT 1 FROM listings l WHERE l.item_id = i.id AND l.status IN ('active', 'reserved'))
           AND NOT EXISTS (SELECT 1 FROM verifications v WHERE v.item_id = i.id AND v.status IN ('draft', 'analyzing', 'pending'))
           LIMIT 1""",
        (user_id, card_id, data["variant"], data["condition"], data["language"])).fetchone()
    t = now()
    if same:
        conn.execute("UPDATE items SET quantity = quantity + ?, updated_at = ? WHERE id = ?",
                     (data["quantity"], t, same["id"]))
        return same["id"]
    cur = conn.execute(
        """INSERT INTO items (user_id, card_id, variant, condition, language, quantity, purchase_cents, notes,
                              created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (user_id, card_id, data["variant"], data["condition"], data["language"], data["quantity"],
         data["purchase_cents"], data["notes"], t, t))
    item_event(conn, cur.lastrowid, user_id, "Toegevoegd aan de verzameling")
    return cur.lastrowid


@bp.post("/verzameling/toevoegen")
@login_required
def add():
    conn = get_db()
    card_id = request.form.get("card_id", "")
    back = safe_next(request.form.get("next"), url_for("public.card", card_id=card_id))
    if not catalog.get_card(conn, card_id):
        flash("Deze kaart bestaat niet in de catalogus.", "error")
        return redirect(back)
    try:
        data = clean_item_form(request.form)
    except ValueError as err:
        flash(str(err), "error")
        return redirect(back)
    add_item(conn, g.user["id"], card_id, data)
    conn.commit()
    flash(f"{data['quantity']}× toegevoegd aan je verzameling.", "success")
    return redirect(back)


@bp.get("/verzameling/scan")
@login_required
def scan():
    return render_template("collection/scan.html")


@bp.post("/api/scan")
@login_required
def api_scan():
    throttle(f"scan:{g.user['id']}", 30, 3600)
    if not ai.available():
        return jsonify(error="De AI-scan is niet ingesteld. Zoek de kaart op naam of nummer."), 503
    upload = request.files.get("photo")
    if not upload:
        return jsonify(error="Geen foto ontvangen."), 400
    try:
        processed = imaging.process_image(upload.read())
        img = processed["data"]
        ident = ai.identify(img)
    except imaging.MediaError as err:
        return jsonify(error=str(err)), 400
    except ai.AIError as err:
        return jsonify(error=str(err)), 502
    if not ident.get("is_trading_card"):
        return jsonify(ident=ident, candidates=[], message="Er lijkt geen Pokémon-kaart op de foto te staan.")
    return jsonify(ident=ident, candidates=catalog.match_identification(get_db(), ident))


@bp.route("/verzameling/import", methods=["GET", "POST"])
@login_required
def import_csv():
    if request.method == "GET":
        return render_template("collection/import.html", report=None)
    conn = get_db()
    upload = request.files.get("file")
    text = (upload.read().decode("utf-8-sig", "replace") if upload else request.form.get("text", ""))[:2_000_000]
    report = {"added": 0, "errors": []}
    try:
        dialect = csv.Sniffer().sniff(text[:2000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    for n, row in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        card_id = row.get("card_id") or row.get("kaart_id") or ""
        if not card_id and row.get("set") and row.get("nummer"):
            match = conn.execute("SELECT id FROM cat.cards WHERE set_id = ? AND (local_id = ? OR ltrim(local_id, '0') = ltrim(?, '0'))",
                                 (row["set"], row["nummer"], row["nummer"])).fetchone()
            card_id = match["id"] if match else ""
        if not card_id or not catalog.get_card(conn, card_id):
            report["errors"].append(f"Regel {n}: kaart niet gevonden ({card_id or row.get('set', '?') + ' ' + row.get('nummer', '?')}).")
            continue
        try:
            data = clean_item_form({
                "variant": row.get("variant") or "normal", "condition": (row.get("staat") or row.get("condition") or "NM").upper(),
                "language": (row.get("taal") or row.get("language") or "EN").upper(),
                "quantity": row.get("aantal") or row.get("quantity") or "1",
                "purchase": row.get("aankoopprijs") or row.get("purchase") or "", "notes": row.get("notitie") or "",
            })
        except ValueError as err:
            report["errors"].append(f"Regel {n}: {err}")
            continue
        add_item(conn, g.user["id"], card_id, data)
        report["added"] += data["quantity"]
        if n > 5000:
            report["errors"].append("Gestopt na 5000 regels.")
            break
    conn.commit()
    return render_template("collection/import.html", report=report)


@bp.get("/verzameling/export.csv")
@login_required
def export_csv():
    conn = get_db()
    out = io.StringIO()
    writer = csv.writer(out, delimiter=";")
    writer.writerow(["card_id", "set", "nummer", "naam", "variant", "staat", "taal", "aantal", "niveau",
                     "grading", "cert", "aankoopprijs", "marktwaarde", "notitie"])
    for r in conn.execute(ITEM_SQL + " WHERE i.user_id = ? AND i.quantity > 0 ORDER BY s.release_date, c.sort_num", (g.user["id"],)):
        value = catalog.variant_price(r, r["variant"])
        writer.writerow([r["card_id"], r["set_id"], r["local_id"], r["card_name"], r["variant"], r["condition"],
                         r["language"], r["quantity"], r["level"],
                         f"{r['grade_company']} {r['grade']}" if r["grade_company"] else "", r["cert_number"] or "",
                         f"{r['purchase_cents'] / 100:.2f}".replace(".", ",") if r["purchase_cents"] else "",
                         f"{value:.2f}".replace(".", ",") if value else "", r["notes"]])
    return Response("﻿" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=kaartkluis-verzameling.csv"})


# ---------------------------------------------------------------- één exemplaar

@bp.get("/item/<int:item_id>")
@login_required
def item(item_id):
    item = own_item(item_id, allow_staff=True)
    conn = get_db()
    card = catalog.get_card(conn, item["card_id"])
    events = conn.execute("SELECT * FROM item_events WHERE item_id = ? ORDER BY created_at, id", (item_id,)).fetchall()
    verifications = conn.execute("SELECT * FROM verifications WHERE item_id = ? AND status != 'draft' ORDER BY id DESC",
                                 (item_id,)).fetchall()
    photos = conn.execute(
        """SELECT m.* FROM media m JOIN verifications v ON v.id = m.verification_id
           WHERE v.item_id = ? AND v.status = 'approved' AND m.kind IN ('front', 'back') ORDER BY v.id DESC, m.kind DESC LIMIT 2""",
        (item_id,)).fetchall()
    listing = market.open_listing(conn, item_id)
    return render_template("collection/item.html", item=item, card=card, events=events, verifications=verifications,
                           photos=photos, listing=listing, value=item_value_cents(item),
                           in_sale=market.in_open_sale(conn, item_id))


@bp.route("/item/<int:item_id>/bewerken", methods=["GET", "POST"])
@login_required
def edit(item_id):
    item = own_item(item_id)
    conn = get_db()
    if request.method == "POST":
        try:
            data = clean_item_form(request.form)
        except ValueError as err:
            flash(str(err), "error")
            return redirect(url_for("collection.edit", item_id=item_id))
        if item["level"] > 0 or item["listing_id"] or item["open_verification"]:
            data["quantity"] = item["quantity"]  # een geverifieerd of te koop gezet exemplaar blijft 1 stuk
        reset = item["level"] > 0 and data["variant"] != item["variant"]
        conn.execute(
            """UPDATE items SET variant = ?, condition = ?, language = ?, quantity = ?, purchase_cents = ?, notes = ?,
                   level = CASE WHEN ? THEN 0 ELSE level END, updated_at = ? WHERE id = ?""",
            (data["variant"], data["condition"], data["language"], data["quantity"], data["purchase_cents"],
             data["notes"], int(reset), now(), item_id))
        if reset:
            item_event(conn, item_id, g.user["id"], "Variant gewijzigd: verificatie vervallen")
            flash("Je hebt de variant gewijzigd. De verificatie gold voor de oude variant en is vervallen.", "info")
        if data["condition"] != item["condition"]:
            item_event(conn, item_id, g.user["id"], f"Staat gewijzigd naar {config.CONDITIONS[data['condition']]}")
        conn.commit()
        flash("Opgeslagen.", "success")
        return redirect(url_for("collection.item", item_id=item_id))
    return render_template("collection/edit.html", item=item)


@bp.post("/item/<int:item_id>/verwijderen")
@login_required
def delete(item_id):
    item = own_item(item_id)
    conn = get_db()
    if item["listing_id"] or market.in_open_sale(conn, item_id) or item["open_verification"]:
        flash("Deze kaart staat te koop, wordt verkocht of wordt geverifieerd. Rond dat eerst af.", "error")
        return redirect(url_for("collection.item", item_id=item_id))
    conn.execute("DELETE FROM cert_registry WHERE item_id = ?", (item_id,))
    has_history = conn.execute(
        "SELECT 1 FROM verifications WHERE item_id = ? UNION SELECT 1 FROM listings WHERE item_id = ? LIMIT 1",
        (item_id, item_id)).fetchone()
    if has_history:
        # Verificaties, foto's en verkoopgeschiedenis blijven bewaard voor fraudecontrole;
        # aantal 0 betekent: niet meer in de verzameling.
        conn.execute("UPDATE items SET quantity = 0, level = 0, updated_at = ? WHERE id = ?", (now(), item_id))
        item_event(conn, item_id, g.user["id"], "Verwijderd uit de verzameling")
    else:
        conn.execute("DELETE FROM item_events WHERE item_id = ?", (item_id,))
        conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
    conn.commit()
    flash("Verwijderd uit je verzameling.", "success")
    return redirect(url_for("collection.overview"))


# ---------------------------------------------------------------- verifiëren

@bp.get("/item/<int:item_id>/verifieer")
@login_required
def verify_choose(item_id):
    item = own_item(item_id)
    return render_template("collection/verify_choose.html", item=item)


@bp.post("/item/<int:item_id>/verifieer/<kind>")
@login_required
def verify_start(item_id, kind):
    item = own_item(item_id)
    conn = get_db()
    try:
        target = verification.split_off_one(conn, item)
        target_item = conn.execute("SELECT * FROM items WHERE id = ?", (target,)).fetchone()
        v = verification.start(conn, target_item, g.user["id"], "graded" if kind == "graded" else "photo")
    except verification.VerifyError as err:
        conn.rollback()
        flash(str(err), "error")
        return redirect(url_for("collection.item", item_id=item_id))
    conn.commit()
    if target != item_id:
        flash("We hebben één exemplaar apart gezet om te verifiëren.", "info")
    return redirect(url_for("collection.verify_capture", vid=v["id"]))


@bp.get("/verificatie/<int:vid>")
@login_required
def verify_capture(vid):
    conn = get_db()
    v = verification.get(conn, vid)
    if not v or v["user_id"] != g.user["id"]:
        abort(404)
    if v["status"] != "draft" or verification.expired(v):
        if v["status"] == "draft":
            flash("De code is verlopen. Start de verificatie opnieuw.", "info")
        return redirect(url_for("collection.item", item_id=v["item_id"]))
    item = own_item(v["item_id"])
    return render_template("collection/verify_capture.html", v=v, item=item,
                           seconds_left=verification.seconds_left(v), graders=config.GRADERS)


@bp.post("/verificatie/<int:vid>/indienen")
@login_required
def verify_submit(vid):
    throttle(f"verify:{g.user['id']}", 20, 3600)
    conn = get_db()
    v = verification.get(conn, vid)
    if not v or v["user_id"] != g.user["id"]:
        return jsonify(error="Niet gevonden."), 404
    files = {}
    for kind in ("front", "back", "video"):
        upload = request.files.get(kind)
        if upload and upload.filename is not None:
            data = upload.read()
            if data:
                files[kind] = (data, "camera" if request.form.get(f"{kind}_source") == "camera" else "file")
    graded = {"company": request.form.get("company"), "cert": request.form.get("cert"), "grade": request.form.get("grade")}
    try:
        verification.submit(conn, v, files, graded if v["kind"] == "graded" else None)
    except verification.VerifyError as err:
        return jsonify(error=str(err)), 400
    flash("Ingediend! We controleren je kaart en laten het je weten (meestal binnen een dag).", "success")
    return jsonify(ok=True, redirect=url_for("collection.item", item_id=v["item_id"]))


# ---------------------------------------------------------------- verlanglijst

@bp.get("/verlanglijst")
@login_required
def wishlist():
    conn = get_db()
    rows = conn.execute(
        """SELECT w.*, c.name AS card_name, c.image, c.local_id, c.price_eur, s.name AS set_name,
                  (SELECT MIN(l.price_cents) FROM listings l JOIN items i ON i.id = l.item_id
                   WHERE i.card_id = w.card_id AND l.status = 'active' AND l.seller_id != w.user_id) AS best_offer
           FROM wishlist w JOIN cat.cards c ON c.id = w.card_id JOIN cat.sets s ON s.id = c.set_id
           WHERE w.user_id = ? ORDER BY w.created_at DESC""", (g.user["id"],)).fetchall()
    return render_template("collection/wishlist.html", rows=rows)


@bp.post("/verlanglijst/<card_id>")
@login_required
def wishlist_toggle(card_id):
    conn = get_db()
    back = safe_next(request.form.get("next"), url_for("public.card", card_id=card_id))
    if request.form.get("action") == "remove":
        conn.execute("DELETE FROM wishlist WHERE user_id = ? AND card_id = ?", (g.user["id"], card_id))
        flash("Van je verlanglijst gehaald.", "info")
    elif catalog.get_card(conn, card_id):
        max_cents = to_cents(request.form.get("max", ""))
        conn.execute("INSERT OR REPLACE INTO wishlist (user_id, card_id, max_cents, created_at) VALUES (?, ?, ?, ?)",
                     (g.user["id"], card_id, max_cents, now()))
        flash("Op je verlanglijst gezet. Je krijgt een melding zodra hij te koop staat.", "success")
    conn.commit()
    return redirect(back)


@bp.app_template_global()
def level_of(item) -> dict:
    return config.LEVELS.get(item["level"] if item else 0, config.LEVELS[0])


@bp.app_template_global()
def grading_lookup(company, number):
    return grading.lookup_url(company, number)


@bp.app_template_global()
def parse_flags(text):
    return loads(text, [])
