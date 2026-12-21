"""Database: twee SQLite-bestanden.

* data/catalog.db  - alle sets, kaarten en prijzen (wordt gevuld door scripts/import_cards.py);
* data/app.db      - gebruikers, verzamelingen, verificaties, bestellingen.

De catalogus hangt als schema `cat` aan elke verbinding, zodat je in één query
kunt koppelen: SELECT ... FROM items i JOIN cat.cards c ON c.id = i.card_id
"""

from __future__ import annotations

import sqlite3
import time

from . import config

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY,
    email           TEXT NOT NULL UNIQUE COLLATE NOCASE,
    username        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL DEFAULT 'user',      -- user | moderator | admin
    created_at      INTEGER NOT NULL,
    banned          INTEGER NOT NULL DEFAULT 0,
    kyc_status      TEXT NOT NULL DEFAULT 'none',      -- none | pending | verified | rejected
    public_profile  INTEGER NOT NULL DEFAULT 1,
    bio             TEXT NOT NULL DEFAULT '',
    city            TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS items (                      -- één regel in iemands verzameling
    id              INTEGER PRIMARY KEY,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    card_id         TEXT NOT NULL,
    variant         TEXT NOT NULL DEFAULT 'normal',
    condition       TEXT NOT NULL DEFAULT 'NM',
    language        TEXT NOT NULL DEFAULT 'EN',
    quantity        INTEGER NOT NULL DEFAULT 1,
    grade_company   TEXT,
    grade           TEXT,
    cert_number     TEXT,
    purchase_cents  INTEGER,
    notes           TEXT NOT NULL DEFAULT '',
    level           INTEGER NOT NULL DEFAULT 0,         -- 0..4, zie config.LEVELS
    photo_media_id  INTEGER,                            -- voorkantfoto uit de goedgekeurde verificatie
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS items_user ON items(user_id);
CREATE INDEX IF NOT EXISTS items_card ON items(card_id);

CREATE TABLE IF NOT EXISTS item_events (                -- herkomst: de geschiedenis reist mee met de kaart
    id          INTEGER PRIMARY KEY,
    item_id     INTEGER NOT NULL,
    user_id     INTEGER,
    event       TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS item_events_item ON item_events(item_id);

CREATE TABLE IF NOT EXISTS wishlist (
    user_id     INTEGER NOT NULL,
    card_id     TEXT NOT NULL,
    max_cents   INTEGER,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (user_id, card_id)
);

CREATE TABLE IF NOT EXISTS verifications (
    id              INTEGER PRIMARY KEY,
    item_id         INTEGER NOT NULL REFERENCES items(id),
    user_id         INTEGER NOT NULL,
    kind            TEXT NOT NULL,                      -- photo | graded
    status          TEXT NOT NULL,                      -- draft | analyzing | pending | approved | rejected | expired
    code            TEXT NOT NULL,                      -- uitdagingscode die in beeld moet staan
    created_at      INTEGER NOT NULL,
    submitted_at    INTEGER,
    cert_company    TEXT,
    cert_number     TEXT,
    cert_grade      TEXT,
    cert_lookup     TEXT,                               -- JSON-antwoord van de gradingdienst
    ai_result       TEXT,                               -- JSON
    ai_verdict      TEXT,
    ai_score        INTEGER,
    flags           TEXT NOT NULL DEFAULT '[]',         -- JSON-lijst met signalen
    checklist       TEXT,                               -- JSON: wat de moderator heeft afgevinkt
    granted_level   INTEGER,
    reviewer_id     INTEGER,
    reviewed_at     INTEGER,
    review_note     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS verifications_status ON verifications(status);

CREATE TABLE IF NOT EXISTS media (
    id              INTEGER PRIMARY KEY,
    verification_id INTEGER NOT NULL,
    user_id         INTEGER NOT NULL,
    kind            TEXT NOT NULL,                      -- video | front | back
    path            TEXT NOT NULL,                      -- relatief t.o.v. UPLOAD_DIR
    mime            TEXT NOT NULL,
    sha256          TEXT NOT NULL,
    dhash           TEXT,                               -- 64-bit perceptuele hash (hex)
    width           INTEGER,
    height          INTEGER,
    size            INTEGER NOT NULL,
    source          TEXT NOT NULL DEFAULT 'camera',     -- camera | file (alleen lokaal)
    created_at      INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS media_sha ON media(sha256);

CREATE TABLE IF NOT EXISTS cert_registry (              -- één certificaat hoort bij precies één account
    company     TEXT NOT NULL,
    number      TEXT NOT NULL,
    item_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (company, number)
);

CREATE TABLE IF NOT EXISTS listings (
    id              INTEGER PRIMARY KEY,
    item_id         INTEGER NOT NULL,
    seller_id       INTEGER NOT NULL,
    price_cents     INTEGER NOT NULL,
    description     TEXT NOT NULL DEFAULT '',
    status          TEXT NOT NULL DEFAULT 'active',     -- active | reserved | sold | withdrawn
    reserved_until  INTEGER,
    order_id        TEXT,
    created_at      INTEGER NOT NULL,
    updated_at      INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS listings_item_open ON listings(item_id) WHERE status IN ('active', 'reserved');
CREATE INDEX IF NOT EXISTS listings_status ON listings(status);

CREATE TABLE IF NOT EXISTS cart (
    user_id     INTEGER NOT NULL,
    listing_id  INTEGER NOT NULL,
    added_at    INTEGER NOT NULL,
    PRIMARY KEY (user_id, listing_id)
);

CREATE TABLE IF NOT EXISTS orders (
    id              TEXT PRIMARY KEY,                   -- geheim token
    number          TEXT NOT NULL UNIQUE,               -- leesbaar, bijv. KK-261221-7K3Q
    buyer_id        INTEGER NOT NULL,
    created_at      INTEGER NOT NULL,
    status          TEXT NOT NULL,                      -- created | open | pending | authorized | paid | canceled | expired | failed | error
    address         TEXT NOT NULL,                      -- JSON
    subtotal_cents  INTEGER NOT NULL,
    shipping_cents  INTEGER NOT NULL,
    hub_cents       INTEGER NOT NULL,
    total_cents     INTEGER NOT NULL,
    provider        TEXT NOT NULL,                      -- mollie | fake
    payment_id      TEXT UNIQUE,
    paid_at         INTEGER,
    conflict        INTEGER NOT NULL DEFAULT 0          -- betaald nadat de reservering verliep
);

CREATE TABLE IF NOT EXISTS shipments (                  -- per verkoper één zending binnen een bestelling
    id                  INTEGER PRIMARY KEY,
    order_id            TEXT NOT NULL,
    seller_id           INTEGER NOT NULL,
    status              TEXT NOT NULL,
    via_hub             INTEGER NOT NULL DEFAULT 0,
    subtotal_cents      INTEGER NOT NULL,
    shipping_cents      INTEGER NOT NULL,
    hub_cents           INTEGER NOT NULL,
    commission_cents    INTEGER NOT NULL,
    payout_cents        INTEGER NOT NULL,
    carrier             TEXT,
    tracking            TEXT,
    shipped_at          INTEGER,
    hub_received_at     INTEGER,
    hub_result          TEXT,
    hub_note            TEXT,
    hub_tracking        TEXT,
    delivered_at        INTEGER,
    completed_at        INTEGER,
    payout_status       TEXT NOT NULL DEFAULT 'none',   -- none | pending | paid | withheld
    paid_out_at         INTEGER,
    refund_id           TEXT
);
CREATE INDEX IF NOT EXISTS shipments_seller ON shipments(seller_id);
CREATE INDEX IF NOT EXISTS shipments_order ON shipments(order_id);

CREATE TABLE IF NOT EXISTS order_lines (
    id              INTEGER PRIMARY KEY,
    order_id        TEXT NOT NULL,
    shipment_id     INTEGER NOT NULL,
    listing_id      INTEGER NOT NULL,
    item_id         INTEGER NOT NULL,
    card_id         TEXT NOT NULL,
    title           TEXT NOT NULL,
    price_cents     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ratings (
    shipment_id INTEGER PRIMARY KEY,
    rater_id    INTEGER NOT NULL,
    seller_id   INTEGER NOT NULL,
    stars       INTEGER NOT NULL,
    comment     TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS disputes (
    id          INTEGER PRIMARY KEY,
    shipment_id INTEGER NOT NULL,
    opened_by   INTEGER NOT NULL,
    reason      TEXT NOT NULL,                          -- not_received | not_as_described | suspected_fake
    message     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'open',           -- open | refunded | rejected
    prev_status TEXT NOT NULL DEFAULT 'shipped',        -- status van de zending vóór het geschil
    resolution  TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    resolved_at INTEGER,
    resolved_by INTEGER
);

CREATE TABLE IF NOT EXISTS reports (
    id          INTEGER PRIMARY KEY,
    reporter_id INTEGER NOT NULL,
    target_type TEXT NOT NULL,                          -- listing | user | item
    target_id   INTEGER NOT NULL,
    reason      TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'open',
    created_at  INTEGER NOT NULL,
    handled_by  INTEGER,
    note        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS notifications (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    text        TEXT NOT NULL,
    link        TEXT NOT NULL DEFAULT '',
    read        INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS notifications_user ON notifications(user_id, read);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY,
    actor_id    INTEGER,
    action      TEXT NOT NULL,
    target      TEXT NOT NULL DEFAULT '',
    detail      TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS value_snapshots (
    user_id     INTEGER NOT NULL,
    day         TEXT NOT NULL,
    value_cents INTEGER NOT NULL,
    PRIMARY KEY (user_id, day)
);
"""


def catalog_schema(prefix: str = "") -> str:
    """Schema van de catalogus. prefix = 'cat.' als de catalogus is gekoppeld via ATTACH."""
    p = prefix
    return f"""
CREATE TABLE IF NOT EXISTS {p}sets (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    serie_id        TEXT,
    serie_name      TEXT,
    release_date    TEXT,
    total           INTEGER,
    official        INTEGER,
    logo            TEXT,
    symbol          TEXT,
    abbreviation    TEXT,
    legal_standard  INTEGER,
    legal_expanded  INTEGER,
    imported_at     INTEGER
);
CREATE TABLE IF NOT EXISTS {p}cards (
    id              TEXT PRIMARY KEY,
    set_id          TEXT NOT NULL,
    local_id        TEXT NOT NULL,
    sort_num        INTEGER NOT NULL DEFAULT 0,
    name            TEXT NOT NULL,
    category        TEXT,
    rarity          TEXT,
    hp              INTEGER,
    types           TEXT,
    stage           TEXT,
    illustrator     TEXT,
    dex_ids         TEXT,
    regulation_mark TEXT,
    image           TEXT,
    variants        TEXT,                               -- JSON: normal, holo, reverse, firstEdition
    prices          TEXT,                               -- JSON: variant -> euro
    price_eur       REAL,
    price_usd       REAL,
    price_updated   INTEGER,
    data            TEXT,                               -- volledige kaartdata (JSON)
    detail_loaded   INTEGER NOT NULL DEFAULT 0,
    updated_at      INTEGER
);
CREATE INDEX IF NOT EXISTS {p}cards_set ON cards(set_id, sort_num, local_id);
CREATE INDEX IF NOT EXISTS {p}cards_price ON cards(price_eur);
CREATE TABLE IF NOT EXISTS {p}price_history (
    card_id TEXT NOT NULL,
    day     TEXT NOT NULL,
    eur     REAL NOT NULL,
    PRIMARY KEY (card_id, day)
);
CREATE VIRTUAL TABLE IF NOT EXISTS {p}cards_fts USING fts5(
    card_id UNINDEXED, name, set_name, illustrator, rarity, local_id,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS {p}meta (key TEXT PRIMARY KEY, value TEXT);
"""


def connect() -> sqlite3.Connection:
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.APP_DB, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.execute("ATTACH DATABASE ? AS cat", (str(config.CATALOG_DB),))
    return conn


def init() -> None:
    conn = connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(APP_SCHEMA)
        conn.executescript(catalog_schema("cat."))
        conn.commit()
    finally:
        conn.close()
    config.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def now() -> int:
    return int(time.time())
