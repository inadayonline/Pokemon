"""Beheer: verificatiewachtrij (moderators), controlecentrum, geschillen, uitbetalingen, gebruikers (beheerders)."""

from __future__ import annotations

import json

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import catalog, config, grading, market, verification
from ..security import role_required
from ..util import audit, get_db, loads, notify, now

bp = Blueprint("admin", __name__, url_prefix="/beheer")

staff = role_required("moderator", "admin")
admin_only = role_required("admin")

CHECKLIST = [
    ("code", "Controlecode zichtbaar en leesbaar naast de kaart"),
    ("live", "Video is live opgenomen: kaart wordt gekanteld en omgedraaid"),
    ("match", "Zelfde kaart als in de catalogus (naam, nummer, set, variant)"),
    ("print", "Drukwerk, lettertype en kleuren kloppen met de referentie"),
    ("back", "Achterkant: juiste blauwtint en randen"),
    ("holo", "Holo-patroon of structuur past bij de variant"),
    ("unique", "Geen hergebruikte of gestolen foto's (zie signalen)"),
]


@bp.get("/")
@staff
def dashboard():
    conn = get_db()
    one = lambda sql, *p: conn.execute(sql, p).fetchone()[0]  # noqa: E731
    stats = {
        "users": one("SELECT COUNT(*) FROM users"),
        "items": one("SELECT COALESCE(SUM(quantity), 0) FROM items WHERE quantity > 0"),
        "verified": one("SELECT COUNT(*) FROM items WHERE level >= 1 AND quantity > 0"),
        "queue": one("SELECT COUNT(*) FROM verifications WHERE status = 'pending'"),
        "analyzing": one("SELECT COUNT(*) FROM verifications WHERE status = 'analyzing'"),
        "listings": one("SELECT COUNT(*) FROM listings WHERE status = 'active'"),
        "hub": one("SELECT COUNT(*) FROM shipments WHERE status IN ('shipped_to_hub', 'at_hub')"),
        "disputes": one("SELECT COUNT(*) FROM disputes WHERE status = 'open'"),
        "payouts": one("SELECT COUNT(*) FROM shipments WHERE payout_status = 'pending'"),
        "reports": one("SELECT COUNT(*) FROM reports WHERE status = 'open'"),
        "kyc": one("SELECT COUNT(*) FROM users WHERE kyc_status = 'pending'"),
        "conflicts": one("SELECT COUNT(*) FROM orders WHERE conflict = 1"),
        "gmv": one("SELECT COALESCE(SUM(subtotal_cents), 0) FROM shipments WHERE status = 'completed'"),
        "commission": one("SELECT COALESCE(SUM(commission_cents), 0) FROM shipments WHERE status = 'completed'"),
        "hub_fees": one("SELECT COALESCE(SUM(hub_cents), 0) FROM shipments WHERE status = 'completed'"),
    }
    return render_template("admin/dashboard.html", stats=stats, catalog_stats=catalog.stats(conn))


# ---------------------------------------------------------------- verificaties

@bp.get("/verificaties")
@staff
def verifications():
    conn = get_db()
    status = request.args.get("status", "pending")
    if status not in ("pending", "analyzing", "approved", "rejected", "alle"):
        status = "pending"
    where = "" if status == "alle" else "WHERE v.status = ?"
    rows = conn.execute(
        f"""SELECT v.*, u.username, c.name AS card_name, c.image, s.name AS set_name, c.local_id
            FROM verifications v JOIN users u ON u.id = v.user_id JOIN items i ON i.id = v.item_id
            JOIN cat.cards c ON c.id = i.card_id JOIN cat.sets s ON s.id = c.set_id
            {where} {"AND" if where else "WHERE"} v.status != 'draft' AND v.status != 'expired'
            ORDER BY v.submitted_at {"ASC" if status == "pending" else "DESC"} LIMIT 200""",
        (status,) if where else ()).fetchall()
    return render_template("admin/verifications.html", rows=rows, status=status)


@bp.route("/verificaties/<int:vid>", methods=["GET", "POST"])
@staff
def verification_detail(vid):
    conn = get_db()
    v = verification.get(conn, vid)
    if not v or v["status"] in ("draft", "expired"):
        abort(404)
    if request.method == "POST":
        decision = request.form.get("decision")
        note = request.form.get("note", "").strip()[:1000]
        checklist = {key: request.form.get(f"check_{key}") == "on" for key, _ in CHECKLIST}
        try:
            if decision == "approve":
                level = int(request.form.get("level", "1"))
                if v["kind"] == "photo" and level == 2 and not all(checklist.values()):
                    raise verification.VerifyError("Voor niveau 2 moeten alle punten van de checklist zijn afgevinkt.")
                if v["kind"] == "photo" and not (checklist["code"] and checklist["match"]):
                    raise verification.VerifyError("Vink minstens 'controlecode' en 'zelfde kaart' af om goed te keuren.")
                verification.approve(conn, v, g.user, level, checklist, note,
                                     transfer_cert=request.form.get("transfer_cert") == "on")
                flash("Goedgekeurd.", "success")
            elif decision == "reject":
                verification.reject(conn, v, g.user, note, suspected_fake=request.form.get("fake") == "on")
                flash("Afgewezen.", "info")
            else:
                abort(400)
        except verification.VerifyError as err:
            conn.rollback()
            flash(str(err), "error")
            return redirect(url_for("admin.verification_detail", vid=vid))
        conn.commit()
        nxt = conn.execute("SELECT id FROM verifications WHERE status = 'pending' ORDER BY submitted_at LIMIT 1").fetchone()
        return redirect(url_for("admin.verification_detail", vid=nxt["id"]) if nxt else url_for("admin.verifications"))

    item = conn.execute("SELECT * FROM items WHERE id = ?", (v["item_id"],)).fetchone()
    card = catalog.get_card(conn, item["card_id"])
    owner = conn.execute("SELECT * FROM users WHERE id = ?", (v["user_id"],)).fetchone()
    media = {m["kind"]: m for m in conn.execute("SELECT * FROM media WHERE verification_id = ?", (vid,))}
    history = conn.execute(
        """SELECT status, COUNT(*) AS n FROM verifications WHERE user_id = ? AND id != ? AND status IN ('approved', 'rejected')
           GROUP BY status""", (v["user_id"], vid)).fetchall()
    return render_template(
        "admin/verification.html", v=v, item=item, card=card, owner=owner, media=media,
        flags=loads(v["flags"], []), ai=loads(v["ai_result"]), lookup=loads(v["cert_lookup"]),
        checklist=CHECKLIST, history={h["status"]: h["n"] for h in history},
        lookup_url=grading.lookup_url(v["cert_company"], v["cert_number"]) if v["cert_company"] else None,
    )


# ---------------------------------------------------------------- controlecentrum

SHIP_SQL = """
    SELECT s.*, o.number, o.buyer_id, o.address, ub.username AS buyer_name, us.username AS seller_name
    FROM shipments s JOIN orders o ON o.id = s.order_id JOIN users ub ON ub.id = o.buyer_id JOIN users us ON us.id = s.seller_id
"""


@bp.get("/controlecentrum")
@admin_only
def hub():
    conn = get_db()
    rows = conn.execute(SHIP_SQL + " WHERE s.status IN ('shipped_to_hub', 'at_hub') ORDER BY s.shipped_at").fetchall()
    done = conn.execute(SHIP_SQL + " WHERE s.hub_result IS NOT NULL ORDER BY s.id DESC LIMIT 20").fetchall()
    rows = [{**dict(r), "lines": market.shipment_lines(conn, r["id"]), "address_data": json.loads(r["address"])} for r in rows]
    return render_template("admin/hub.html", rows=rows, done=done)


@bp.post("/controlecentrum/<int:shipment_id>")
@admin_only
def hub_action(shipment_id):
    conn = get_db()
    shipment = market.get_shipment(conn, shipment_id)
    if not shipment:
        abort(404)
    try:
        action = request.form.get("action")
        if action == "receive":
            market.hub_receive(conn, shipment, g.user)
        elif action in ("approve", "reject"):
            market.hub_decide(conn, shipment, g.user, action == "approve", request.form.get("note", ""),
                              request.form.get("tracking", ""))
        else:
            abort(400)
    except market.MarketError as err:
        conn.rollback()
        flash(str(err), "error")
        return redirect(url_for("admin.hub"))
    conn.commit()
    flash("Bijgewerkt.", "success")
    return redirect(url_for("admin.hub"))


# ---------------------------------------------------------------- geschillen, uitbetalingen, bestellingen

@bp.get("/geschillen")
@admin_only
def disputes():
    conn = get_db()
    rows = conn.execute(
        """SELECT d.*, s.order_id, s.subtotal_cents, s.shipping_cents, s.hub_cents, s.carrier, s.tracking, o.number,
                  ub.username AS buyer_name, us.username AS seller_name
           FROM disputes d JOIN shipments s ON s.id = d.shipment_id JOIN orders o ON o.id = s.order_id
           JOIN users ub ON ub.id = o.buyer_id JOIN users us ON us.id = s.seller_id
           ORDER BY d.status = 'open' DESC, d.created_at DESC LIMIT 100""").fetchall()
    return render_template("admin/disputes.html", rows=rows, reasons=market.DISPUTE_REASONS)


@bp.post("/geschillen/<int:dispute_id>")
@admin_only
def dispute_resolve(dispute_id):
    conn = get_db()
    dispute = conn.execute("SELECT * FROM disputes WHERE id = ?", (dispute_id,)).fetchone()
    if not dispute:
        abort(404)
    try:
        market.resolve_dispute(conn, dispute, g.user, request.form.get("decision", ""), request.form.get("note", ""))
    except market.MarketError as err:
        conn.rollback()
        flash(str(err), "error")
        return redirect(url_for("admin.disputes"))
    conn.commit()
    flash("Geschil afgehandeld.", "success")
    return redirect(url_for("admin.disputes"))


@bp.get("/uitbetalingen")
@admin_only
def payouts():
    conn = get_db()
    rows = conn.execute(SHIP_SQL + " WHERE s.payout_status IN ('pending', 'paid') ORDER BY s.payout_status = 'pending' DESC, "
                        "s.completed_at DESC LIMIT 200").fetchall()
    return render_template("admin/payouts.html", rows=rows)


@bp.post("/uitbetalingen/<int:shipment_id>")
@admin_only
def payout(shipment_id):
    conn = get_db()
    shipment = market.get_shipment(conn, shipment_id)
    if not shipment:
        abort(404)
    try:
        market.mark_paid_out(conn, shipment, g.user)
    except market.MarketError as err:
        flash(str(err), "error")
        return redirect(url_for("admin.payouts"))
    conn.commit()
    flash("Gemarkeerd als uitbetaald.", "success")
    return redirect(url_for("admin.payouts"))


@bp.get("/bestellingen")
@admin_only
def orders():
    conn = get_db()
    rows = conn.execute(
        """SELECT o.*, u.username FROM orders o JOIN users u ON u.id = o.buyer_id
           ORDER BY o.conflict = 1 DESC, o.created_at DESC LIMIT 200""").fetchall()
    return render_template("admin/orders.html", rows=rows)


@bp.post("/bestellingen/<order_id>/terugbetalen")
@admin_only
def order_refund(order_id):
    conn = get_db()
    order = market.get_order(conn, order_id)
    if not order:
        abort(404)
    try:
        market.refund_order(conn, order, g.user, request.form.get("note", ""))
    except market.MarketError as err:
        conn.rollback()
        flash(str(err), "error")
        return redirect(url_for("admin.orders"))
    conn.commit()
    flash("Terugbetaald en kaarten vrijgegeven.", "success")
    return redirect(url_for("admin.orders"))


# ---------------------------------------------------------------- gebruikers, meldingen, logboek

@bp.get("/gebruikers")
@admin_only
def users():
    conn = get_db()
    q = request.args.get("q", "").strip()
    rows = conn.execute(
        """SELECT u.*, (SELECT COUNT(*) FROM items i WHERE i.user_id = u.id AND i.quantity > 0) AS n_items,
                  (SELECT COUNT(*) FROM verifications v WHERE v.user_id = u.id AND v.status = 'rejected') AS n_rejected,
                  (SELECT COUNT(*) FROM shipments s WHERE s.seller_id = u.id AND s.status = 'completed') AS n_sales
           FROM users u WHERE u.username LIKE ? OR u.email LIKE ?
           ORDER BY u.kyc_status = 'pending' DESC, u.created_at DESC LIMIT 200""", (f"%{q}%", f"%{q}%")).fetchall()
    return render_template("admin/users.html", rows=rows, q=q)


@bp.post("/gebruikers/<int:user_id>")
@admin_only
def user_action(user_id):
    conn = get_db()
    person = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if not person:
        abort(404)
    action = request.form.get("action")
    if person["id"] == g.user["id"] and action in ("ban", "role_user", "role_moderator"):
        flash("Dat kun je niet bij je eigen account doen.", "error")
        return redirect(url_for("admin.users"))
    updates = {
        "ban": ("banned", 1), "unban": ("banned", 0), "kyc_verified": ("kyc_status", "verified"),
        "kyc_rejected": ("kyc_status", "rejected"), "role_user": ("role", "user"),
        "role_moderator": ("role", "moderator"), "role_admin": ("role", "admin"),
    }
    if action not in updates:
        abort(400)
    column, value = updates[action]
    conn.execute(f"UPDATE users SET {column} = ? WHERE id = ?", (value, user_id))
    if action == "ban":
        conn.execute("UPDATE listings SET status = 'withdrawn', updated_at = ? WHERE seller_id = ? AND status = 'active'",
                     (now(), user_id))
    if action.startswith("kyc_"):
        notify(conn, user_id, "Je identiteit is geverifieerd: je kunt nu ook duurdere kaarten verkopen."
               if value == "verified" else "Je identiteitsverificatie is niet gelukt. Probeer het opnieuw via Account.",
               "/account")
    audit(conn, g.user["id"], f"gebruiker.{action}", f"user:{user_id}")
    conn.commit()
    flash(f"@{person['username']}: bijgewerkt.", "success")
    return redirect(url_for("admin.users", q=request.args.get("q", "")))


@bp.get("/meldingen")
@staff
def reports():
    conn = get_db()
    rows = conn.execute(
        """SELECT r.*, u.username FROM reports r JOIN users u ON u.id = r.reporter_id
           ORDER BY r.status = 'open' DESC, r.created_at DESC LIMIT 200""").fetchall()
    return render_template("admin/reports.html", rows=rows)


@bp.post("/meldingen/<int:report_id>")
@staff
def report_close(report_id):
    conn = get_db()
    conn.execute("UPDATE reports SET status = 'closed', handled_by = ?, note = ? WHERE id = ?",
                 (g.user["id"], request.form.get("note", "").strip()[:500], report_id))
    audit(conn, g.user["id"], "melding.gesloten", f"melding:{report_id}")
    conn.commit()
    return redirect(url_for("admin.reports"))


@bp.get("/logboek")
@admin_only
def audit_log():
    rows = get_db().execute(
        """SELECT a.*, u.username FROM audit_log a LEFT JOIN users u ON u.id = a.actor_id
           ORDER BY a.created_at DESC, a.id DESC LIMIT 300""").fetchall()
    return render_template("admin/audit.html", rows=rows)


@bp.app_template_global()
def report_link(target_type, target_id):
    return {"listing": f"/advertentie/{target_id}", "item": f"/item/{target_id}"}.get(target_type, "/beheer/gebruikers")


@bp.app_template_global()
def config_levels():
    return config.LEVELS
