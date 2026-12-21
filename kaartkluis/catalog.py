"""Alles rond de kaartencatalogus: zoeken, sets, prijzen en het verversen van één kaart."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time

from . import tcgdex

log = logging.getLogger("kaartkluis.catalog")

# Prijzen van een kaart live bijwerken als ze ouder zijn dan een dag (uit in tests).
ONLINE_REFRESH = os.environ.get("ONLINE_REFRESH", "1") not in ("0", "false", "nee")
PRICE_MAX_AGE = 24 * 3600

TYPES = {
    "Grass": "Gras", "Fire": "Vuur", "Water": "Water", "Lightning": "Bliksem", "Psychic": "Psychisch",
    "Fighting": "Vechten", "Darkness": "Duisternis", "Metal": "Metaal", "Fairy": "Fee", "Dragon": "Draak",
    "Colorless": "Kleurloos",
}
CATEGORIES = {"Pokemon": "Pokémon", "Trainer": "Trainer", "Energy": "Energie"}
SORTS = {
    "relevantie": "Relevantie", "nieuw": "Nieuwste sets", "oud": "Oudste sets", "prijs_hoog": "Prijs (hoog–laag)",
    "prijs_laag": "Prijs (laag–hoog)", "naam": "Naam (A–Z)",
}

CARD_SELECT = """
    SELECT c.*, s.name AS set_name, s.logo AS set_logo, s.symbol AS set_symbol, s.total AS set_total,
           s.official AS set_official, s.release_date, s.serie_name, s.abbreviation AS set_abbr
    FROM cat.cards c JOIN cat.sets s ON s.id = c.set_id
"""


def image(base: str | None, quality: str = "high") -> str:
    return tcgdex.image_url(base, quality) or "/static/img/kaart-placeholder.svg"


def card_data(card) -> dict:
    try:
        return json.loads(card["data"]) if card and card["data"] else {}
    except (TypeError, ValueError):
        return {}


def card_prices(card) -> dict:
    try:
        return json.loads(card["prices"]) if card and card["prices"] else {}
    except (TypeError, ValueError):
        return {}


def variant_price(card, variant: str) -> float | None:
    """Marktwaarde (Cardmarket-trend, EUR) van een variant, met terugval op de hoofdprijs."""
    prices = card_prices(card)
    return prices.get(variant) or prices.get("default") or prices.get("holo") or prices.get("normal") or (
        card["price_eur"] if card else None
    )


def get_card(conn: sqlite3.Connection, card_id: str):
    return conn.execute(CARD_SELECT + " WHERE c.id = ?", (card_id,)).fetchone()


_refresh_lock = threading.Lock()
_recent_attempts: dict[str, float] = {}


def ensure_fresh(conn: sqlite3.Connection, card):
    """Haalt details en prijzen op als die ontbreken of ouder zijn dan een dag. Faalt stil."""
    if not ONLINE_REFRESH or card is None:
        return card
    fresh = card["detail_loaded"] and card["price_updated"] and time.time() - card["price_updated"] < PRICE_MAX_AGE
    if fresh:
        return card
    with _refresh_lock:
        if time.time() - _recent_attempts.get(card["id"], 0) < 600:
            return card
        _recent_attempts[card["id"]] = time.time()
    try:
        row = tcgdex.parse_card(tcgdex.get(f"cards/{tcgdex.quote(card['id'])}", timeout=6, retries=1))
        tcgdex.upsert_card(conn, row, prefix="cat.")
        conn.commit()
        return get_card(conn, card["id"])
    except (tcgdex.TcgdexError, KeyError, ValueError, sqlite3.Error) as err:
        log.warning("Kaart %s niet ververst: %s", card["id"], err)
        conn.rollback()
        return card


def _fts(q: str) -> str | None:
    tokens = re.findall(r"\w+", q.lower())[:8]
    return " ".join(f'"{t}"*' for t in tokens) if tokens else None


def search(conn, q="", set_id="", rarity="", type_="", category="", sort="relevantie", page=1, per_page=48):
    where, params = [], []
    q = (q or "").strip()[:100]
    m = re.search(r"([A-Za-z]{0,4}\d+)\s*/\s*([A-Za-z]{0,4}\d+)", q)
    if m:  # '4/102' of 'TG01/TG30': zoek op kaartnummer
        num = m.group(1)
        where.append("(c.local_id = ? COLLATE NOCASE OR ltrim(c.local_id, '0') = ltrim(?, '0'))")
        params += [num, num]
        total_txt = re.sub(r"\D", "", m.group(2))
        if total_txt and not m.group(2)[0].isalpha():
            where.append("(s.official = ? OR s.total = ?)")
            params += [int(total_txt), int(total_txt)]
        q = (q[: m.start()] + q[m.end():]).strip()
    fts = _fts(q)
    if fts:
        where.append("c.id IN (SELECT card_id FROM cat.cards_fts WHERE cards_fts MATCH ?)")
        params.append(fts)
    if set_id:
        where.append("c.set_id = ?")
        params.append(set_id)
    if rarity:
        where.append("c.rarity = ?")
        params.append(rarity)
    if type_ in TYPES:
        where.append("c.types LIKE ?")
        params.append(f'%"{type_}"%')
    if category in CATEGORIES:
        where.append("c.category = ?")
        params.append(category)
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    order = {
        "nieuw": "s.release_date DESC, c.sort_num, c.local_id",
        "oud": "s.release_date ASC, c.sort_num, c.local_id",
        "prijs_hoog": "c.price_eur IS NULL, c.price_eur DESC",
        "prijs_laag": "c.price_eur IS NULL, c.price_eur ASC",
        "naam": "c.name COLLATE NOCASE, s.release_date DESC",
    }.get(sort)
    if order is None:
        if q:
            order = "(lower(c.name) = lower(?)) DESC, s.release_date DESC, c.sort_num"
        elif set_id:
            order = "c.sort_num, c.local_id"
        else:
            order = "s.release_date DESC, c.sort_num"
    order_params = [q] if order.startswith("(lower(c.name)") else []
    try:
        total = conn.execute(
            "SELECT COUNT(*) FROM cat.cards c JOIN cat.sets s ON s.id = c.set_id" + clause, params
        ).fetchone()[0]
        page = max(1, int(page))
        rows = conn.execute(
            CARD_SELECT + clause + f" ORDER BY {order} LIMIT ? OFFSET ?",
            params + order_params + [per_page, (page - 1) * per_page],
        ).fetchall()
    except sqlite3.OperationalError as err:  # bijv. een vreemde zoekterm voor FTS
        log.warning("Zoeken mislukt (%s): %s", q, err)
        return [], 0
    return rows, total


def suggestions(conn, q: str, limit: int = 8) -> list[dict]:
    rows, _ = search(conn, q=q, per_page=limit)
    return [
        {
            "id": r["id"], "name": r["name"], "set": r["set_name"], "number": r["local_id"],
            "total": r["set_official"], "image": image(r["image"], "low"), "price": r["price_eur"],
        }
        for r in rows
    ]


def sets_grouped(conn) -> list[tuple[str, list]]:
    rows = conn.execute(
        """SELECT s.*, (SELECT COUNT(*) FROM cat.cards c WHERE c.set_id = s.id) AS n_cards
           FROM cat.sets s ORDER BY s.release_date DESC, s.name"""
    ).fetchall()
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["serie_name"] or "Overig", []).append(r)
    return list(groups.items())


def get_set(conn, set_id: str):
    return conn.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM cat.cards c WHERE c.set_id = s.id) AS n_cards FROM cat.sets s WHERE s.id = ?",
        (set_id,),
    ).fetchone()


def set_value(conn, set_id: str) -> float:
    row = conn.execute("SELECT SUM(price_eur) FROM cat.cards WHERE set_id = ?", (set_id,)).fetchone()
    return row[0] or 0.0


_rarities: list[str] = []


def rarities(conn) -> list[str]:
    global _rarities
    if not _rarities:
        _rarities = [r[0] for r in conn.execute(
            "SELECT DISTINCT rarity FROM cat.cards WHERE rarity IS NOT NULL ORDER BY rarity")]
    return _rarities


def price_history(conn, card_id: str, days: int = 365) -> list[tuple[str, float]]:
    rows = conn.execute(
        "SELECT day, eur FROM cat.price_history WHERE card_id = ? AND day >= date('now', ?) ORDER BY day",
        (card_id, f"-{days} days"),
    ).fetchall()
    return [(r["day"], r["eur"]) for r in rows]


def stats(conn) -> dict:
    try:
        row = conn.execute(
            """SELECT (SELECT COUNT(*) FROM cat.sets) AS sets, (SELECT COUNT(*) FROM cat.cards) AS cards,
                      (SELECT COUNT(*) FROM cat.cards WHERE price_eur IS NOT NULL) AS priced,
                      (SELECT value FROM cat.meta WHERE key = 'last_import') AS last_import"""
        ).fetchone()
        return dict(row)
    except sqlite3.Error:
        return {"sets": 0, "cards": 0, "priced": 0, "last_import": None}


def top_cards(conn, limit: int = 12):
    """Duurste kaarten voor de homepage. Prijzen die bij 3+ kaarten exact gelijk zijn (bijv. € 5.550 bij
    verschillende XY-promo's) zijn koppelfouten in de brondata; die laten we hier weg."""
    return conn.execute(
        CARD_SELECT + """ WHERE c.price_eur IS NOT NULL AND c.price_eur NOT IN (
            SELECT price_eur FROM cat.cards WHERE price_eur >= 100 GROUP BY price_eur HAVING COUNT(*) > 2)
          ORDER BY c.price_eur DESC LIMIT ?""", (limit,)).fetchall()


def number_matches(local_id: str, printed: str) -> bool:
    a, b = str(local_id).strip().upper(), str(printed).strip().upper()
    if not a or not b:
        return False
    if a == b:
        return True
    if a.isdigit() and b.isdigit():
        return int(a) == int(b)
    return a.lstrip("0") == b.lstrip("0")


def match_identification(conn, ident: dict, limit: int = 8) -> list[dict]:
    """Zoekt kaarten die passen bij wat de AI op de foto las (naam, nummer, settotaal, setnaam)."""
    name = (ident.get("name") or "").strip()
    number = (ident.get("card_number") or "").strip()
    total = re.sub(r"\D", "", ident.get("set_total") or "")
    set_name = (ident.get("set_name") or "").strip().lower()
    pool: dict[str, sqlite3.Row] = {}
    if name:
        for r in search(conn, q=name, per_page=200)[0]:
            pool[r["id"]] = r
    if number:
        q = f"{number}/{total}" if total else number
        for r in search(conn, q=q, per_page=200)[0]:
            pool[r["id"]] = r
    scored = []
    for r in pool.values():
        score = 0
        if name and r["name"].lower() == name.lower():
            score += 5
        elif name and name.lower() in r["name"].lower():
            score += 3
        if number and number_matches(r["local_id"], number):
            score += 4
        if total and total.isdigit() and int(total) in (r["set_official"] or -1, r["set_total"] or -1):
            score += 2
        if set_name and r["set_name"] and (set_name in r["set_name"].lower() or r["set_name"].lower() in set_name):
            score += 3
        scored.append((score, r))
    scored.sort(key=lambda x: (-x[0], x[1]["release_date"] or ""), reverse=False)
    return [
        {
            "id": r["id"], "name": r["name"], "set": r["set_name"], "number": r["local_id"],
            "total": r["set_official"], "image": image(r["image"], "low"), "score": s, "price": r["price_eur"],
        }
        for s, r in scored[:limit]
        if s > 0
    ]
