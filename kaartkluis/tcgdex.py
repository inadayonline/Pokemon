"""Koppeling met TCGdex (https://tcgdex.dev): open, gratis API met alle Pokémon TCG-sets en -kaarten,
inclusief dagelijkse Cardmarket-prijzen (EUR) en TCGplayer-prijzen (USD).

Gebruikt door scripts/import_cards.py (alles in één keer) en door de site zelf
(één kaart verversen als de prijs ouder is dan een dag).
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.tcgdex.net/v2"
LANG = "en"
USER_AGENT = "KaartKluis/1.0 (catalogus-import)"
# Pokémon TCG Pocket bestaat alleen digitaal; die kaarten kun je niet fysiek bezitten.
EXCLUDED_SERIES = {"tcgp"}
VARIANT_KEYS = ("normal", "holo", "reverse", "firstEdition")


class TcgdexError(RuntimeError):
    pass


class NotFound(TcgdexError):
    pass


def get(path: str, timeout: float = 20, retries: int = 4):
    url = f"{API_BASE}/{LANG}/{path}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    delay = 1.0
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as err:
            if err.code == 404:
                raise NotFound(url) from err
            if err.code not in (429, 500, 502, 503, 504) or attempt == retries - 1:
                raise TcgdexError(f"HTTP {err.code} voor {url}") from err
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            if attempt == retries - 1:
                raise TcgdexError(f"{url} onbereikbaar: {err}") from err
        time.sleep(delay)
        delay *= 2
    raise TcgdexError(url)


def quote(card_id: str) -> str:
    return urllib.parse.quote(card_id, safe="")


def sort_num(local_id: str) -> int:
    """'4' -> 4, 'TG01' -> 10001 (na de hoofdset), 'H' -> 99999."""
    local_id = str(local_id)
    m = re.match(r"\d+", local_id)
    if m:
        return int(m.group())
    m = re.search(r"\d+", local_id)
    return 10000 + int(m.group()) if m else 99999


def _num(value):
    return round(float(value), 2) if isinstance(value, (int, float)) and value > 0 else None


def _cardmarket(cm, reverse: bool = False):
    """Cardmarket: 'trend' is de beste dagprijs; '-holo'-velden zijn voor de reverse/foil-versie."""
    if not isinstance(cm, dict):
        return None
    keys = ("trend-holo", "avg30-holo", "avg-holo") if reverse else ("trend", "avg30", "avg")
    for key in keys:
        value = _num(cm.get(key))
        if value:
            return value
    return None


def _tcgplayer(tp):
    if not isinstance(tp, dict):
        return None
    for sub in tp.values():
        if isinstance(sub, dict):
            for key in ("marketPrice", "midPrice", "lowPrice"):
                value = _num(sub.get(key))
                if value:
                    return value
    return None


def extract_prices(card: dict) -> tuple[dict, float | None, float | None]:
    """Geeft ({variant: euro}, hoofdprijs in euro, prijs in dollar)."""
    prices: dict[str, float] = {}
    usd = None
    for vd in card.get("variants_detailed") or []:
        if not isinstance(vd, dict):
            continue
        kind = vd.get("type") or "normal"
        key = "firstEdition" if "1st-edition" in (vd.get("stamp") or []) else kind
        if key not in VARIANT_KEYS or key in prices:
            continue
        pricing = vd.get("pricing") or {}
        value = _cardmarket(pricing.get("cardmarket"), reverse=(kind == "reverse")) or (
            _cardmarket(pricing.get("cardmarket")) if kind == "reverse" else None
        )
        if value:
            prices[key] = value
        usd = usd or _tcgplayer(pricing.get("tcgplayer"))
    top = card.get("pricing") or {}
    value = _cardmarket(top.get("cardmarket"))
    if value:
        prices.setdefault("default", value)
    reverse = _cardmarket(top.get("cardmarket"), reverse=True)
    if reverse:
        prices.setdefault("reverse", reverse)
    usd = usd or _tcgplayer(top.get("tcgplayer"))
    variants = card.get("variants") or {}
    for key in ("reverse", "firstEdition"):
        if variants.get(key) is False:
            prices.pop(key, None)  # deze variant bestaat niet van deze kaart
    main =prices.get("default") or prices.get("holo") or prices.get("normal") or next(iter(prices.values()), None)
    return prices, main, usd


def parse_card(card: dict) -> dict:
    prices, main, usd = extract_prices(card)
    hp = card.get("hp")
    try:
        hp = int(hp) if hp not in (None, "") else None
    except (TypeError, ValueError):
        hp = None
    now = int(time.time())
    return {
        "id": card["id"],
        "set_id": (card.get("set") or {}).get("id") or card["id"].rsplit("-", 1)[0],
        "local_id": str(card.get("localId", "")),
        "sort_num": sort_num(card.get("localId", "")),
        "name": card.get("name") or "?",
        "category": card.get("category"),
        "rarity": card.get("rarity"),
        "hp": hp,
        "types": json.dumps(card.get("types") or []),
        "stage": card.get("stage"),
        "illustrator": card.get("illustrator"),
        "dex_ids": json.dumps(card.get("dexId") or []),
        "regulation_mark": card.get("regulationMark"),
        "image": card.get("image"),
        "variants": json.dumps(card.get("variants") or {}),
        "prices": json.dumps(prices),
        "price_eur": main,
        "price_usd": usd,
        "price_updated": now,
        "data": json.dumps(card, ensure_ascii=False),
        "detail_loaded": 1,
        "updated_at": now,
    }


CARD_COLUMNS = (
    "id", "set_id", "local_id", "sort_num", "name", "category", "rarity", "hp", "types", "stage",
    "illustrator", "dex_ids", "regulation_mark", "image", "variants", "prices", "price_eur", "price_usd",
    "price_updated", "data", "detail_loaded", "updated_at",
)


def upsert_card(conn: sqlite3.Connection, row: dict, prefix: str = "") -> None:
    cols = ", ".join(CARD_COLUMNS)
    marks = ", ".join(f":{c}" for c in CARD_COLUMNS)
    updates = ", ".join(f"{c} = excluded.{c}" for c in CARD_COLUMNS if c != "id")
    conn.execute(f"INSERT INTO {prefix}cards ({cols}) VALUES ({marks}) ON CONFLICT(id) DO UPDATE SET {updates}", row)
    if row["price_eur"]:
        conn.execute(
            f"INSERT OR REPLACE INTO {prefix}price_history (card_id, day, eur) VALUES (?, date('now'), ?)",
            (row["id"], row["price_eur"]),
        )


def image_url(base: str | None, quality: str = "high") -> str | None:
    """TCGdex levert alleen een basis-URL; kwaliteit en formaat plak je erachter."""
    return f"{base}/{quality}.webp" if base else None
