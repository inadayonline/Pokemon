"""Kleine hulpfuncties die overal gebruikt worden: database per verzoek, geld, tijd, meldingen, logboek."""

from __future__ import annotations

import json
import secrets
import sqlite3
import time

from flask import g

from . import db

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # zonder 0/O, 1/I/L


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = db.connect()
    return g.db


def close_db(_exc=None) -> None:
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def now() -> int:
    return int(time.time())


def new_code(length: int = 4) -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(length))


def money(cents) -> str:
    """1234567 -> '€ 12.345,67' (Nederlandse notatie)."""
    if cents is None:
        return "–"
    cents = int(round(cents))
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    euros = f"{cents // 100:,}".replace(",", ".")
    return f"{sign}€ {euros},{cents % 100:02d}"


def euro(value) -> str:
    return "–" if value is None else money(round(float(value) * 100))


def to_cents(text) -> int | None:
    """'12,50' / '12.50' / '€ 1.234,50' -> centen. None bij ongeldige invoer."""
    if text is None:
        return None
    s = str(text).strip().replace("€", "").replace(" ", "")
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        value = float(s)
    except ValueError:
        return None
    if value < 0 or value != value or value > 10_000_000:
        return None
    return int(round(value * 100))


def ago(ts) -> str:
    if not ts:
        return "–"
    diff = now() - int(ts)
    if diff < 60:
        return "zojuist"
    if diff < 3600:
        return f"{diff // 60} min geleden"
    if diff < 86400:
        return f"{diff // 3600} uur geleden"
    if diff < 86400 * 30:
        days = diff // 86400
        return "gisteren" if days == 1 else f"{days} dagen geleden"
    return date(ts)


MONTHS = ["jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec"]


def date(ts) -> str:
    if not ts:
        return "–"
    t = time.localtime(int(ts))
    return f"{t.tm_mday} {MONTHS[t.tm_mon - 1]} {t.tm_year}"


def datetime_str(ts) -> str:
    if not ts:
        return "–"
    return date(ts) + time.strftime(", %H:%M", time.localtime(int(ts)))


def notify(conn: sqlite3.Connection, user_id: int, text: str, link: str = "") -> None:
    conn.execute(
        "INSERT INTO notifications (user_id, text, link, created_at) VALUES (?, ?, ?, ?)",
        (user_id, text, link, now()),
    )


def notify_staff(conn: sqlite3.Connection, text: str, link: str = "", roles=("admin",)) -> None:
    marks = ",".join("?" * len(roles))
    for row in conn.execute(f"SELECT id FROM users WHERE role IN ({marks}) AND banned = 0", roles):
        notify(conn, row["id"], text, link)


def audit(conn: sqlite3.Connection, actor_id, action: str, target: str = "", detail="") -> None:
    if not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False)
    conn.execute(
        "INSERT INTO audit_log (actor_id, action, target, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (actor_id, action, target, detail, now()),
    )


def item_event(conn: sqlite3.Connection, item_id: int, user_id, event: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO item_events (item_id, user_id, event, detail, created_at) VALUES (?, ?, ?, ?, ?)",
        (item_id, user_id, event, detail, now()),
    )


def loads(text, default=None):
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default
