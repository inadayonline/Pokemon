"""Importeert de volledige Pokémon TCG-catalogus van TCGdex in data/catalog.db.

Gebruik:
  .venv/bin/python scripts/import_cards.py                  # alles: sets, kaarten, details en prijzen (hervat waar hij bleef)
  .venv/bin/python scripts/import_cards.py --sets-only      # alleen sets en kaartnamen (snel, ±1 minuut)
  .venv/bin/python scripts/import_cards.py --set sv03.5     # één set (opnieuw) ophalen
  .venv/bin/python scripts/import_cards.py --owned-only     # prijzen verversen van kaarten in verzamelingen,
                                                            # advertenties en verlanglijsten (dagelijks draaien)
  .venv/bin/python scripts/import_cards.py --refresh        # alle details en prijzen opnieuw ophalen

Een volledige import doet ±24.000 verzoeken en duurt ongeveer 5 à 10 minuten.
"""

from __future__ import annotations

import argparse
import concurrent.futures as futures
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kaartkluis import config, tcgdex  # noqa: E402
from kaartkluis.db import catalog_schema  # noqa: E402


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.CATALOG_DB, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(catalog_schema(""))
    return conn


def log(msg: str) -> None:
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def import_sets(conn: sqlite3.Connection, workers: int, only: str | None) -> int:
    if only:
        set_ids = [only]
    else:
        set_ids = [s["id"] for s in tcgdex.get("sets")]
    log(f"{len(set_ids)} sets gevonden, details ophalen…")
    now = int(time.time())
    n_cards = skipped = 0
    with futures.ThreadPoolExecutor(workers) as pool:
        jobs = {pool.submit(tcgdex.get, f"sets/{tcgdex.quote(sid)}"): sid for sid in set_ids}
        for job in futures.as_completed(jobs):
            try:
                s = job.result()
            except tcgdex.TcgdexError as err:
                log(f"  overgeslagen: {jobs[job]} ({err})")
                continue
            serie = s.get("serie") or {}
            if serie.get("id") in tcgdex.EXCLUDED_SERIES:
                skipped += 1
                continue
            count = s.get("cardCount") or {}
            legal = s.get("legal") or {}
            abbr = (s.get("abbreviation") or {}).get("official") or s.get("tcgOnline")
            conn.execute(
                """INSERT INTO sets (id, name, serie_id, serie_name, release_date, total, official, logo, symbol,
                       abbreviation, legal_standard, legal_expanded, imported_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET name = excluded.name, serie_id = excluded.serie_id,
                       serie_name = excluded.serie_name, release_date = excluded.release_date, total = excluded.total,
                       official = excluded.official, logo = excluded.logo, symbol = excluded.symbol,
                       abbreviation = excluded.abbreviation, legal_standard = excluded.legal_standard,
                       legal_expanded = excluded.legal_expanded, imported_at = excluded.imported_at""",
                (s["id"], s.get("name") or s["id"], serie.get("id"), serie.get("name"), s.get("releaseDate"),
                 count.get("total"), count.get("official"), s.get("logo"), s.get("symbol"), abbr,
                 int(bool(legal.get("standard"))), int(bool(legal.get("expanded"))), now),
            )
            for c in s.get("cards") or []:
                conn.execute(
                    """INSERT INTO cards (id, set_id, local_id, sort_num, name, image, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET set_id = excluded.set_id, local_id = excluded.local_id,
                           sort_num = excluded.sort_num, name = excluded.name, image = excluded.image""",
                    (c["id"], s["id"], str(c.get("localId", "")), tcgdex.sort_num(c.get("localId", "")),
                     c.get("name") or "?", c.get("image"), now),
                )
                n_cards += 1
    conn.commit()
    log(f"Sets klaar: {n_cards} kaarten in de lijst ({skipped} digitale Pocket-sets overgeslagen).")
    return n_cards


def owned_card_ids() -> list[str]:
    if not config.APP_DB.exists():
        return []
    app = sqlite3.connect(config.APP_DB)
    try:
        rows = app.execute(
            """SELECT card_id FROM items UNION SELECT card_id FROM wishlist
               UNION SELECT i.card_id FROM listings l JOIN items i ON i.id = l.item_id WHERE l.status = 'active'"""
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        app.close()
    return [r[0] for r in rows]


def import_details(conn: sqlite3.Connection, card_ids: list[str], workers: int) -> None:
    total = len(card_ids)
    if not total:
        log("Geen kaartdetails op te halen.")
        return
    log(f"Details en prijzen ophalen voor {total} kaarten met {workers} tegelijk…")
    done = failed = 0
    started = time.time()
    with futures.ThreadPoolExecutor(workers) as pool:
        jobs = {pool.submit(tcgdex.get, f"cards/{tcgdex.quote(cid)}"): cid for cid in card_ids}
        for job in futures.as_completed(jobs):
            try:
                tcgdex.upsert_card(conn, tcgdex.parse_card(job.result()))
                done += 1
            except tcgdex.TcgdexError as err:
                failed += 1
                if failed <= 20:
                    log(f"  mislukt: {jobs[job]} ({err})")
            if (done + failed) % 500 == 0:
                conn.commit()
                rate = (done + failed) / max(time.time() - started, 1)
                left = (total - done - failed) / max(rate, 0.1)
                log(f"  {done + failed}/{total} · nog ±{int(left // 60)} min")
    conn.commit()
    log(f"Details klaar: {done} gelukt, {failed} mislukt (opnieuw draaien pakt de rest op).")


def rebuild_search(conn: sqlite3.Connection) -> None:
    conn.execute("DELETE FROM cards_fts")
    conn.execute(
        """INSERT INTO cards_fts (card_id, name, set_name, illustrator, rarity, local_id)
           SELECT c.id, c.name, s.name, COALESCE(c.illustrator, ''), COALESCE(c.rarity, ''), c.local_id
           FROM cards c JOIN sets s ON s.id = c.set_id"""
    )
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_import', datetime('now'))")
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('source', 'TCGdex (tcgdex.dev)')")
    conn.commit()
    log("Zoekindex bijgewerkt.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sets-only", action="store_true")
    parser.add_argument("--set", dest="only_set")
    parser.add_argument("--owned-only", action="store_true")
    parser.add_argument("--refresh", action="store_true")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=0, help="maximaal aantal kaartdetails (om te testen)")
    args = parser.parse_args()

    conn = connect()
    if args.owned_only:
        import_details(conn, owned_card_ids(), args.workers)
        conn.close()
        return

    import_sets(conn, args.workers, args.only_set)
    rebuild_search(conn)
    if args.sets_only:
        conn.close()
        return

    where, params = ("1", []) if args.refresh else ("detail_loaded = 0", [])
    if args.only_set:
        where, params = "set_id = ?", [args.only_set]
    ids = [r[0] for r in conn.execute(f"SELECT id FROM cards WHERE {where} ORDER BY set_id, sort_num", params)]
    if args.limit:
        ids = ids[: args.limit]
    import_details(conn, ids, args.workers)
    rebuild_search(conn)
    conn.close()


if __name__ == "__main__":
    main()
