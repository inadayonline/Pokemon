"""Inloggen, rollen, CSRF-bescherming en een eenvoudige rem op te veel pogingen."""

from __future__ import annotations

import functools
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque

from flask import abort, flash, g, redirect, request, session, url_for

from .util import get_db

CSRF_EXEMPT = {"market.mollie_webhook"}


def csrf_token() -> str:
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


def check_csrf() -> None:
    if request.method in ("GET", "HEAD", "OPTIONS") or request.endpoint in CSRF_EXEMPT:
        return
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or ""
    expected = session.get("_csrf") or ""
    if not expected or not hmac.compare_digest(sent, expected):
        abort(400, description="Je sessie is verlopen. Ververs de pagina en probeer het opnieuw.")


def load_user() -> None:
    g.user = None
    uid = session.get("uid")
    if uid is None:
        return
    user = get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if user is None or user["banned"]:
        session.pop("uid", None)
        return
    g.user = user


def login_user(user_id: int) -> None:
    csrf = session.get("_csrf")
    session.clear()  # voorkomt sessie-fixatie
    session["uid"] = user_id
    if csrf:
        session["_csrf"] = csrf
    session.permanent = True


def safe_next(target: str | None, fallback: str = "/") -> str:
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return fallback


def login_required(view):
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if g.get("user") is None:
            if request.path.startswith("/api/"):
                return {"error": "Log eerst in."}, 401
            flash("Log eerst in om verder te gaan.", "info")
            return redirect(url_for("account.login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)

    return wrapper


def role_required(*roles):
    def decorator(view):
        @functools.wraps(view)
        @login_required
        def wrapper(*args, **kwargs):
            if g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapper

    return decorator


def is_staff(user=None) -> bool:
    user = user if user is not None else g.get("user")
    return bool(user) and user["role"] in ("moderator", "admin")


def is_admin(user=None) -> bool:
    user = user if user is not None else g.get("user")
    return bool(user) and user["role"] == "admin"


class RateLimiter:
    """Telt pogingen per sleutel binnen een tijdvenster (in het geheugen; per proces)."""

    def __init__(self) -> None:
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def hit(self, key: str, limit: int, window: int) -> bool:
        """True = mag; False = te veel pogingen."""
        cutoff = time.monotonic() - window
        with self.lock:
            q = self.hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(time.monotonic())
            return True

    def reset(self) -> None:
        with self.lock:
            self.hits.clear()


limiter = RateLimiter()


def client_ip() -> str:
    return request.headers.get("X-Real-IP") or request.remote_addr or "?"


def throttle(key: str, limit: int, window: int) -> None:
    if not limiter.hit(key, limit, window):
        abort(429, description="Te veel pogingen. Wacht even en probeer het opnieuw.")


def require(cond, message: str = "Dat mag niet.", code: int = 403) -> None:
    if not cond:
        abort(code, description=message)


def flash_errors(errors) -> None:
    for err in errors:
        flash(err, "error")
