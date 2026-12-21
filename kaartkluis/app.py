"""Flask-app: zet alles in elkaar (blueprints, filters, beveiliging, onderhoud)."""

from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from flask import Flask, g, render_template, request
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

from . import ai, catalog, config, db, market, security, util, verification

log = logging.getLogger("kaartkluis")

_housekeeping = {"last": 0.0}
_housekeeping_lock = threading.Lock()


def housekeeping() -> None:
    """Hooguit eens per minuut: verlopen reserveringen vrijgeven en oude zendingen automatisch afronden."""
    with _housekeeping_lock:
        if time.monotonic() - _housekeeping["last"] < 60:
            return
        _housekeeping["last"] = time.monotonic()
    conn = util.get_db()
    market.release_expired(conn)
    market.auto_complete(conn)
    conn.execute("UPDATE verifications SET status = 'expired' WHERE status = 'draft' AND created_at < ?",
                 (util.now() - config.CHALLENGE_MINUTES * 60,))
    conn.commit()


def create_app() -> Flask:
    db.init()
    app = Flask(__name__)
    if config.TRUST_PROXY:
        # Achter nginx: IP-adres en https van de bezoeker uit de proxyheaders halen (één proxy).
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config.update(
        SECRET_KEY=config.SECRET_KEY,
        MAX_CONTENT_LENGTH=60 * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=not config.IS_LOCAL,
        SESSION_COOKIE_NAME="kk_session",
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        TEMPLATES_AUTO_RELOAD=True,
    )

    from .views import account, admin, collection, public, shop

    for bp in (public.bp, account.bp, collection.bp, shop.bp, admin.bp):
        app.register_blueprint(bp)

    app.teardown_appcontext(util.close_db)

    @app.before_request
    def before():
        security.load_user()
        security.check_csrf()
        if request.endpoint != "static":
            housekeeping()

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        resp.headers.setdefault("Permissions-Policy", "camera=(self), microphone=(), geolocation=()")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob: https://assets.tcgdex.net; media-src 'self' blob:; "
            "script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'self'; "
            "form-action 'self' https://www.mollie.com https://*.mollie.com; base-uri 'self'",
        )
        if request.path.startswith(("/api/", "/media/")) or g.get("user"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(HTTPException)
    def http_error(err):
        if request.path.startswith("/api/"):
            return {"error": err.description}, err.code
        titles = {400: "Er ging iets mis", 403: "Geen toegang", 404: "Niet gevonden", 413: "Bestand te groot",
                  429: "Even rustig aan"}
        messages = {400: "Dit verzoek klopt niet. Ververs de pagina en probeer het opnieuw.",
                    403: "Je hebt geen toegang tot deze pagina.",
                    404: "Deze pagina bestaat niet (meer).",
                    405: "Deze actie kan zo niet.",
                    413: "Het bestand is te groot om te uploaden.",
                    429: "Je doet dit te vaak achter elkaar. Wacht even en probeer het opnieuw."}
        # Eigen teksten uit abort(code, "…") tonen we; de Engelse standaardtekst van Werkzeug niet.
        custom = err.description and err.description != type(err).description
        message = err.description if custom else messages.get(err.code, "Er ging iets mis.")
        return render_template("error.html", code=err.code, title=titles.get(err.code, "Fout"), message=message), err.code

    @app.errorhandler(Exception)
    def server_error(err):
        log.exception("Onverwachte fout bij %s", request.path)
        if request.path.startswith("/api/"):
            return {"error": "Er ging iets mis op de server."}, 500
        return render_template("error.html", code=500, title="Er ging iets mis",
                               message="Er ging iets mis op de server. Probeer het later opnieuw."), 500

    app.jinja_env.filters.update(
        money=util.money, euro=util.euro, ago=util.ago, date=util.date, datetime=util.datetime_str,
        img=catalog.image, loads=util.loads,
    )

    @app.context_processor
    def globals_():
        user = g.get("user")
        counts = {"notes": 0, "cart": 0, "queue": 0}
        if user:
            conn = util.get_db()
            counts["notes"] = conn.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read = 0",
                                           (user["id"],)).fetchone()[0]
            counts["cart"] = conn.execute("SELECT COUNT(*) FROM cart WHERE user_id = ?", (user["id"],)).fetchone()[0]
            if security.is_staff(user):
                counts["queue"] = conn.execute(
                    "SELECT COUNT(*) FROM verifications WHERE status = 'pending'").fetchone()[0]
        return {
            "csrf_token": security.csrf_token, "user": user, "counts": counts, "cfg": config,
            "is_staff": security.is_staff(user), "is_admin": security.is_admin(user), "ai_available": ai.available(),
            "TYPES": catalog.TYPES, "CATEGORIES": catalog.CATEGORIES,
            "SHIPMENT_LABELS": market.SHIPMENT_LABELS, "ORDER_LABELS": market.ORDER_LABELS,
            "PAYOUT_LABELS": market.PAYOUT_LABELS, "VERIFICATION_LABELS": verification.STATUS_LABELS,
        }

    return app
