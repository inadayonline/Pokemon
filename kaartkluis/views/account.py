"""Account: registreren, inloggen, profiel, wachtwoord, identiteitsverificatie (KYC) en meldingen."""

from __future__ import annotations

import re

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..security import client_ip, login_required, login_user, safe_next, throttle
from ..util import audit, get_db, notify_staff, now

bp = Blueprint("account", __name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,24}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@bp.route("/registreren", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(url_for("collection.overview"))
    form = request.form
    if request.method == "POST":
        throttle(f"register:{client_ip()}", 10, 3600)
        email = form.get("email", "").strip().lower()
        username = form.get("username", "").strip()
        password = form.get("password", "")
        errors = []
        if not EMAIL_RE.match(email) or len(email) > 120:
            errors.append("Vul een geldig e-mailadres in.")
        if not USERNAME_RE.match(username):
            errors.append("Kies een gebruikersnaam van 3 tot 24 tekens (letters, cijfers of _).")
        if len(password) < 10:
            errors.append("Kies een wachtwoord van minimaal 10 tekens.")
        if password != form.get("password2", ""):
            errors.append("De wachtwoorden zijn niet gelijk.")
        if form.get("age") != "on":
            errors.append("Je moet 16 jaar of ouder zijn om een account te maken.")
        if form.get("terms") != "on":
            errors.append("Ga akkoord met de voorwaarden en de privacyverklaring.")
        conn = get_db()
        if not errors and conn.execute("SELECT 1 FROM users WHERE email = ? OR username = ?", (email, username)).fetchone():
            errors.append("Dit e-mailadres of deze gebruikersnaam is al in gebruik.")
        if errors:
            for err in errors:
                flash(err, "error")
            return render_template("auth/register.html", form=form), 400
        first = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        cur = conn.execute(
            "INSERT INTO users (email, username, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
            (email, username, generate_password_hash(password), "admin" if first else "user", now()),
        )
        audit(conn, cur.lastrowid, "account.aangemaakt", f"user:{cur.lastrowid}", "eerste account: beheerder" if first else "")
        conn.commit()
        login_user(cur.lastrowid)
        flash("Welkom bij KaartKluis! Voeg je eerste kaarten toe via de catalogus of de scanner."
              + (" Je bent de eerste gebruiker en daarom beheerder." if first else ""), "success")
        return redirect(url_for("collection.overview"))
    return render_template("auth/register.html", form={})


@bp.route("/inloggen", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ident = request.form.get("ident", "").strip().lower()
        throttle(f"login:{client_ip()}", 20, 900)
        throttle(f"login-id:{ident}", 8, 900)
        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE email = ? OR lower(username) = ?", (ident, ident)).fetchone()
        if not user or not check_password_hash(user["password_hash"], request.form.get("password", "")):
            flash("E-mailadres/gebruikersnaam of wachtwoord klopt niet.", "error")
            return render_template("auth/login.html", ident=ident), 401
        if user["banned"]:
            flash("Dit account is geblokkeerd. Neem contact op als je denkt dat dit niet klopt.", "error")
            return render_template("auth/login.html", ident=ident), 403
        login_user(user["id"])
        return redirect(safe_next(request.args.get("next"), url_for("collection.overview")))
    return render_template("auth/login.html", ident="")


@bp.post("/uitloggen")
def logout():
    session.clear()
    flash("Je bent uitgelogd.", "info")
    return redirect(url_for("public.home"))


@bp.route("/account", methods=["GET", "POST"])
@login_required
def settings():
    conn = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "profile":
            bio = request.form.get("bio", "").strip()[:500]
            city = request.form.get("city", "").strip()[:60]
            public = 1 if request.form.get("public_profile") == "on" else 0
            conn.execute("UPDATE users SET bio = ?, city = ?, public_profile = ? WHERE id = ?",
                         (bio, city, public, g.user["id"]))
            conn.commit()
            flash("Profiel opgeslagen.", "success")
        elif action == "password":
            throttle(f"pw:{g.user['id']}", 5, 900)
            if not check_password_hash(g.user["password_hash"], request.form.get("current", "")):
                flash("Je huidige wachtwoord klopt niet.", "error")
            elif len(request.form.get("new", "")) < 10:
                flash("Kies een nieuw wachtwoord van minimaal 10 tekens.", "error")
            elif request.form.get("new") != request.form.get("new2"):
                flash("De nieuwe wachtwoorden zijn niet gelijk.", "error")
            else:
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                             (generate_password_hash(request.form["new"]), g.user["id"]))
                audit(conn, g.user["id"], "account.wachtwoord", f"user:{g.user['id']}")
                conn.commit()
                flash("Wachtwoord gewijzigd.", "success")
        elif action == "kyc":
            if g.user["kyc_status"] in ("none", "rejected"):
                conn.execute("UPDATE users SET kyc_status = 'pending' WHERE id = ?", (g.user["id"],))
                notify_staff(conn, f"@{g.user['username']} vraagt identiteitsverificatie aan.", "/beheer/gebruikers")
                audit(conn, g.user["id"], "kyc.aangevraagd", f"user:{g.user['id']}")
                conn.commit()
                flash("Aanvraag ontvangen. In de live-versie loopt dit via Mollie (verkopers-onboarding).", "success")
        return redirect(url_for("account.settings"))
    return render_template("auth/account.html")


@bp.get("/meldingen")
@login_required
def notifications():
    conn = get_db()
    rows = conn.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC, id DESC LIMIT 100",
                        (g.user["id"],)).fetchall()
    conn.execute("UPDATE notifications SET read = 1 WHERE user_id = ? AND read = 0", (g.user["id"],))
    conn.commit()
    return render_template("notifications.html", rows=rows)
